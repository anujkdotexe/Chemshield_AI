import datetime
import json
import re
import time

from jinja2 import Template

from src.core.constants import (
    BOILING_POINTS_CELSIUS,
    CAS_TO_NAME,
    MASTER_CHEMICAL_DATABASE,
    PHYSICAL_PROPERTIES,
)
from src.core.logger import logger
from src.core.models import SDSDocument, SDSSection
from src.core.state import AgentState
from src.infrastructure.llm_client import chat as llm_chat
from src.utils.ghs_rules import (
    determine_overall_signal_word,
    get_carcinogen_info,
    get_mixture_un_transport_info,
    load_pictogram_svg,
)

SDS_SECTION_TITLES = [
    (1, "Identification"),
    (2, "Hazard(s) Identification"),
    (3, "Composition / Information on Ingredients"),
    (4, "First-Aid Measures"),
    (5, "Fire-Fighting Measures"),
    (6, "Accidental Release Measures"),
    (7, "Handling and Storage"),
    (8, "Exposure Controls / Personal Protection"),
    (9, "Physical and Chemical Properties"),
    (10, "Stability and Reactivity"),
    (11, "Toxicological Information"),
    (12, "Ecological Information"),
    (13, "Disposal Considerations"),
    (14, "Transport Information"),
    (15, "Regulatory Information"),
    (16, "Other Information"),
]

# Standard RCRA Waste Codes mapping for pure substances
_RCRA_CODES = {
    "benzene": "U019 (Toxic waste, Ignitable waste)",
    "toluene": "U220 (Toxic waste)",
    "methanol": "U154 (Ignitable waste, Toxic waste)",
    "acetone": "U002 (Ignitable waste)",
    "formaldehyde": "U122 (Toxic waste)",
    "chloroform": "U044 (Toxic waste)",
    "phenol": "U188 (Toxic waste)",
}

try:
    with open("templates/sds_template.html", "r", encoding="utf-8") as _f:
        _SDS_TEMPLATE_STR = _f.read()
except Exception:
    _SDS_TEMPLATE_STR = ""


def _clean_section_title(sec_num: int, raw_title: str) -> str:
    """Strip leading redundant prefixes like '1.', 'SECTION 1:', '1 -' from section title."""
    cleaned = re.sub(r'^(?:SECTION\s*\d+[\s:-]*)?(?:\d+[\s.:-]*)?', '', raw_title, flags=re.IGNORECASE).strip()
    return cleaned if cleaned else raw_title


def _build_physical_props_str(chem_names: list[str]) -> str:
    """
    Build a physical properties summary string from PHYSICAL_PROPERTIES for the
    actual chemicals in the formulation: strictly distinguishing component properties
    from mixture properties.
    """
    bps = []
    fps = []
    vapor_pressures = []
    densities = []
    solubility_parts = []

    for c_name in chem_names:
        c_low = c_name.lower().strip()
        p = PHYSICAL_PROPERTIES.get(c_low, {})
        if p.get("boiling_point_c") is not None:
            bps.append(f"{c_name.title()}: {p['boiling_point_c']}°C")
        if p.get("flash_point_c") is not None:
            fps.append(f"{c_name.title()}: {p['flash_point_c']}°C")
        if p.get("vapor_pressure_kpa") is not None:
            vapor_pressures.append(f"{c_name.title()}: {p['vapor_pressure_kpa']} kPa at 20°C")
        if p.get("density_g_cm3") is not None:
            densities.append(p["density_g_cm3"])
        if p.get("water_solubility"):
            solubility_parts.append(f"{c_name.title()}: {p['water_solubility']}")

    bp_str = f"Component Boiling Points: {'; '.join(bps)}. Mixture Boiling Point: Not determined experimentally for this formulation (potential biphasic or azeotropic behavior)." if bps else "Boiling Point: Not determined for mixture."
    fp_str = f"Component Flash Points: {'; '.join(fps)}. Mixture Flash Point: Not determined experimentally for mixture dilution." if fps else "Flash Point: Not applicable / Not determined for mixture."

    avg_density = round(sum(densities) / len(densities), 3) if densities else None
    density_str = f"Relative Density (Estimated): ~{avg_density} g/cm³ at 20°C" if avg_density else "Relative Density: Not determined"

    vp_str = f"Component Vapor Pressures: {'; '.join(vapor_pressures)}. Mixture Vapor Pressure: Not determined experimentally." if vapor_pressures else "Vapor Pressure: Not determined"
    sol_str = f"Water Solubility: {'; '.join(solubility_parts)}" if solubility_parts else "Water Solubility: Refer to individual component data"

    return f"{bp_str}\n• {fp_str}\n• {density_str}\n• {vp_str}\n• {sol_str}"


def _build_exposure_limits_str(chem_names: list[str]) -> str:
    """
    Build an exposure limits string for Section 8 from MASTER_CHEMICAL_DATABASE
    for only the actual chemicals in the formulation, strictly citing exact OSHA standards
    without inventing unsupported ceilings.
    """
    lines = []
    for c_name in chem_names:
        c_low = c_name.lower().strip()
        if c_low == "water":
            continue
        entry = MASTER_CHEMICAL_DATABASE.get(c_low)
        if entry:
            pel = entry.get("pel_ppm")
            stel = entry.get("stel_ppm")
            ceiling = entry.get("ceiling_ppm")
            action_level = entry.get("action_level_ppm")
            mg_m3 = entry.get("pel_mg_m3")
            standard = entry.get("standard", "29 CFR 1910.1000")

            parts = []
            if pel is not None:
                parts.append(f"OSHA PEL: {pel} ppm (8-hour TWA)")
            if stel is not None:
                parts.append(f"STEL: {stel} ppm (15-minute STEL)")
            if action_level is not None:
                parts.append(f"Action Level: {action_level} ppm")
            if ceiling is not None:
                parts.append(f"Ceiling: {ceiling} ppm")
            if mg_m3 is not None and pel is None:
                parts.append(f"OSHA PEL: {mg_m3} mg/m³")

            limit_text = ", ".join(parts) if parts else "OSHA PEL: Not established"
            lines.append(f"• {c_name.title()}: {limit_text} ({standard})")

    return "\n".join(lines) if lines else "No regulated hazardous chemical components in database."


def _build_thermal_warnings(chem_names: list[str], hardware: list) -> str:
    """
    Build storage/handling thermal warnings from actual formulation data.
    """
    warnings = []
    for h in hardware:
        if h.target_temperature_celsius is not None:
            target_t = h.target_temperature_celsius
            for c_name in chem_names:
                c_low = c_name.lower().strip()
                bp = BOILING_POINTS_CELSIUS.get(c_low)
                if bp is None:
                    p = PHYSICAL_PROPERTIES.get(c_low, {})
                    bp = p.get("boiling_point_c")
                if bp is not None and target_t >= bp:
                    warnings.append(
                        f"HEAT WARNING: {target_t}°C is at or above the boiling point of {c_name.title()} ({bp}°C). "
                        f"This builds vapour and pressure. Stay below {bp - 10:.0f}°C or use a closed condensing system."
                    )
    if warnings:
        return "\n".join(warnings)
    return "Store tightly closed in a cool, dry, ventilated place, away from heat and direct sunlight."


def _build_expert_sections(
    product_name: str,
    chem_names: list[str],
    ingredients_sec3_str: str,
    signal_word: str,
    pictogram_codes_str: str,
    ghs_hazards_str: str,
    physical_props_str: str,
    exposure_limits_str: str,
    carcinogen_str: str,
    transport_str: str,
    storage_warning_str: str,
    target_region_spec: str,
) -> list[SDSSection]:
    """
    The fallback sheet, used when the language model cannot write one.

    It states only what the built in data supports. Anything that would need
    testing or a registry lookup says so instead of guessing.
    """
    today_str = datetime.datetime.now(datetime.timezone.utc).date().strftime("%B %d, %Y")
    hazardous = ", ".join(c.title() for c in chem_names if c.lower().strip() != "water") or "none identified"
    rcra = "; ".join(
        f"{c.title()}: {_RCRA_CODES[c.lower().strip()]}" for c in chem_names if c.lower().strip() in _RCRA_CODES
    ) or "No listed waste code found in our data. Check the local rules."
    standards = "; ".join(
        f"{c.title()}: {MASTER_CHEMICAL_DATABASE[c.lower().strip()]['standard']}"
        for c in chem_names if MASTER_CHEMICAL_DATABASE.get(c.lower().strip(), {}).get("standard")
    ) or "OSHA 29 CFR 1910.1200 Hazard Communication Standard"

    section_texts = [
        f"Product name: {product_name}\n"
        "Recommended use: laboratory work by trained people.\n"
        "Responsible party: TO BE COMPLETED BY THE LAB OR MANUFACTURER\n"
        "Emergency telephone: TO BE COMPLETED. In an emergency, call your local emergency number.\n"
        "This is a DRAFT written by software. A safety professional must review it before use.",

        f"Signal word: {signal_word}\n"
        f"Pictograms: {pictogram_codes_str}\n"
        f"Hazard statements for the ingredients (from PubChem): {ghs_hazards_str}\n"
        "These describe the pure ingredients. The mixture has not been classified by testing.\n"
        "Precautions: keep away from heat and flames. Do not breathe vapour. Wear gloves and eye protection.",

        f"Ingredients:\n{ingredients_sec3_str}",

        "Inhaled: move to fresh air and get medical help if unwell.\n"
        "On skin: remove contaminated clothing and rinse with water for 15 minutes.\n"
        "In eyes: rinse with water for 15 minutes and get medical help.\n"
        "Swallowed: rinse the mouth, do not induce vomiting and call a doctor or poison centre.",

        "Use water spray, foam, dry chemical or carbon dioxide.\n"
        "Burning material can give off toxic fumes. Firefighters need breathing apparatus and protective clothing.",

        "Clear the area, remove ignition sources and ventilate.\n"
        "Absorb with an inert material such as sand or vermiculite and seal it in a labelled waste container.\n"
        "Keep it out of drains and soil.",

        "Use in a fume hood or with good ventilation. Avoid contact with skin and eyes.\n"
        f"{storage_warning_str}",

        f"Exposure limits:\n{exposure_limits_str}\n"
        "Ventilation: fume hood or local exhaust, with an eyewash station and shower nearby.\n"
        f"Protection: chemical splash goggles, a lab coat and gloves chosen for {hazardous}.\n"
        "Use a respirator if air levels can exceed the limits.",

        f"Ingredient data. The mixture itself has not been tested.\n• {physical_props_str}",

        "Stable under normal conditions.\n"
        "Avoid heat, flames, sparks and strong oxidising agents. Check the ingredient data sheets for other incompatibilities.",

        f"Cancer classifications for the ingredients:\n{carcinogen_str}\n"
        "Other health effects of this mixture have not been determined. See the hazard statements in section 2.",

        "Not determined for this mixture. Keep it out of drains, water and soil.",

        f"Dispose of it as hazardous chemical waste through a licensed service.\nUS waste codes: {rcra}",

        f"Estimate from the ingredients: {transport_str}\n"
        "Confirm the classification with a shipping specialist before transport.",

        f"Prepared with reference to {target_region_spec}.\n"
        f"Rules that name these ingredients: {standards}\n"
        "Inventory listings and reporting duties have not been checked.",

        f"Revision date: {today_str}\n"
        "Draft written by ChemShield AI. It is not a certified safety data sheet and needs review by a safety professional.",
    ]
    return [
        SDSSection(section_number=num, title=title, content=text)
        for (num, title), text in zip(SDS_SECTION_TITLES, section_texts, strict=True)
    ]


def _parse_llm_sections(raw_text: str) -> list[SDSSection] | None:
    """
    Multi-strategy parser for LLM SDS output:
    1. Direct json.loads
    2. Markdown code block cleanup
    3. Regex array extraction
    """
    if not raw_text or len(raw_text.strip()) < 50:
        return None

    cleaned = raw_text.strip()
    if cleaned.startswith("```json"):
        cleaned = cleaned[7:]
    elif cleaned.startswith("```"):
        cleaned = cleaned[3:]
    cleaned = cleaned.removesuffix("```")
    cleaned = cleaned.strip()

    # Strategy 1: Direct JSON parse
    try:
        data = json.loads(cleaned, strict=False)
        if isinstance(data, list) and len(data) >= 14:
            secs = []
            for item in data:
                sec = SDSSection.model_validate(item)
                sec.title = _clean_section_title(sec.section_number, sec.title)
                secs.append(sec)
            return secs
    except Exception as e:
        logger.debug(f"[SDSAuthorAgent] Direct JSON parse strategy not applicable: {e}")

    # Strategy 2: Regex JSON array extraction
    match = re.search(r'\[\s*\{.*\}\s*\]', cleaned, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(), strict=False)
            if isinstance(data, list) and len(data) >= 14:
                secs = []
                for item in data:
                    sec = SDSSection.model_validate(item)
                    sec.title = _clean_section_title(sec.section_number, sec.title)
                    secs.append(sec)
                return secs
        except Exception as e:
            logger.debug(f"[SDSAuthorAgent] Regex JSON parse strategy not applicable: {e}")

    return None


async def run_sds_author_agent(state: AgentState) -> AgentState:
    """
    GHS SDS Authoring Agent.
    Synthesizes formulation information and PubChem data into a complete 16-section SDS HTML document.
    All section content is derived dynamically from the actual formulation, no hardcoded chemical names.
    """
    start_time = time.time()
    logger.info("[SDSAuthorAgent] Generating 16-Section GHS Safety Data Sheet...")

    # Determine product name
    if state.chemicals:
        chem_names = [c.name for c in state.chemicals]
        product_name = "Formulation: " + " + ".join(chem_names)
    else:
        chem_names = []
        product_name = state.user_input[:40]

    # Collect pictograms and signal word from actual PubChem data
    all_pictograms = set()
    for p_data in state.pubchem_data.values():
        if isinstance(p_data, dict):
            for pic in p_data.get("ghs_pictogram_codes", []):
                all_pictograms.add(pic)

    has_hazard_data = any(
        p.get("signal_word") or p.get("hazard_statements")
        for p in state.pubchem_data.values() if isinstance(p, dict)
    )
    signal_word = determine_overall_signal_word(state.pubchem_data) if has_hazard_data else "NOT DETERMINED"

    # Section 3: Verified CAS numbers from MASTER_CHEMICAL_DATABASE, PHYSICAL_PROPERTIES, then PubChem
    ingredient_cas_list = []
    for c in state.chemicals:
        name_lower = c.name.lower().strip()
        cas_num = None
        if name_lower in MASTER_CHEMICAL_DATABASE and MASTER_CHEMICAL_DATABASE[name_lower].get("cas_number"):
            cas_num = MASTER_CHEMICAL_DATABASE[name_lower]["cas_number"]
        elif name_lower in PHYSICAL_PROPERTIES:
            cas_num = PHYSICAL_PROPERTIES[name_lower].get("cas")
        else:
            p_data = state.pubchem_data.get(c.name) or {}
            cas_num = p_data.get("cas_number")

        if not cas_num or cas_num == "Data not available":
            for cas_k, name_v in CAS_TO_NAME.items():
                if name_v == name_lower:
                    cas_num = cas_k
                    break

        if not cas_num or cas_num == "Data not available":
            cas_num = "Not Available"

        conc_str = c.concentration or "Not specified"
        if conc_str != "Not specified" and not any(u in conc_str.lower() for u in ["%", "ppm", "mg", "g"]):
            conc_str = f"{conc_str}% w/w"
        elif "%" in conc_str and not any(u in conc_str.lower() for u in ["w/w", "v/v", "wt"]):
            conc_str = f"{conc_str} w/w"

        ingredient_cas_list.append(f"{c.name.title()} (CAS {cas_num}): {conc_str}")

    ingredients_sec3_str = "; ".join(ingredient_cas_list) if ingredient_cas_list else "None specified"

    # Section 7: Dynamically computed storage/handling thermal warnings
    storage_warning_str = _build_thermal_warnings(chem_names, state.hardware)

    # Section 8: Dynamically computed exposure limits for actual chemicals only
    exposure_limits_str = _build_exposure_limits_str(chem_names)

    # Section 9: Dynamically computed physical properties for actual chemicals only
    physical_props_str = _build_physical_props_str(chem_names)

    # Section 14: Transport classification, derived from actual mixture composition
    t_info = get_mixture_un_transport_info(chem_names)
    transport_str = (
        f"UN Number: {t_info['un_number']}, "
        f"Proper Shipping Name: {t_info['shipping_name']}, "
        f"Transport Hazard Class: {t_info['class']}, "
        f"Packing Group: {t_info['packing_group']}, "
        f"Marine Pollutant: {t_info['marine_pollutant']}"
    )

    # Section 11: Carcinogen classification from actual chemicals
    carcinogen_info_list = []
    for c_name in chem_names:
        c_info = get_carcinogen_info(c_name)
        if c_info:
            carcinogen_info_list.append(
                f"{c_name.title()}: IARC {c_info['iarc']}, NTP: {c_info['ntp']}, "
                f"OSHA: {c_info['osha']}, Prop 65: {c_info['prop65']}"
            )

    carcinogen_str = (
        "; ".join(carcinogen_info_list)
        if carcinogen_info_list
        else "No components listed on IARC, NTP, or OSHA carcinogen registries for this formulation."
    )

    lang_names = {
        "en": "English",
        "es": "Spanish (Español)",
        "fr": "French (Français)",
        "de": "German (Deutsch)",
        "ja": "Japanese (日本語)",
    }
    target_lang = lang_names.get(state.language.lower(), "English")

    region_specs = {
        "US": "US OSHA HCS 29 CFR 1910.1200 (aligned with GHS Rev. 7)",
        "EU": "EU REACH (EC 1907/2006) & CLP (EC 1272/2008)",
        "JP": "Japan JIS Z 7253:2019 / ISHL",
        "CA": "Canada WHMIS 2015 / HPR",
        "GB": "UK GB-CLP / HSE Regulations",
    }
    target_region_spec = region_specs.get(state.region.upper(), f"OSHA HazCom / GHS Rev. 7 ({state.region})")

    # Build a dynamic GHS hazard summary from PubChem data for Section 2
    ghs_hazards_from_pubchem = []
    for p_data in state.pubchem_data.values():
        if isinstance(p_data, dict):
            for stmt in p_data.get("hazard_statements", [])[:5]:
                if stmt and stmt not in ghs_hazards_from_pubchem:
                    ghs_hazards_from_pubchem.append(stmt)

    ghs_hazards_str = "; ".join(ghs_hazards_from_pubchem) if ghs_hazards_from_pubchem else "none found. Check the ingredient data sheets."
    pictogram_codes_str = ", ".join(sorted(all_pictograms)) if all_pictograms else "none found"

    # Pre-generate expert sections as authoritative baseline
    expert_sections = _build_expert_sections(
        product_name=product_name,
        chem_names=chem_names,
        ingredients_sec3_str=ingredients_sec3_str,
        signal_word=signal_word,
        pictogram_codes_str=pictogram_codes_str,
        ghs_hazards_str=ghs_hazards_str,
        physical_props_str=physical_props_str,
        exposure_limits_str=exposure_limits_str,
        carcinogen_str=carcinogen_str,
        transport_str=transport_str,
        storage_warning_str=storage_warning_str,
        target_region_spec=target_region_spec,
    )

    # Prompt LLM for structured 16 sections, all context is dynamically derived
    prompt = (
        f"Generate an authoritative, {target_region_spec} compliant Safety Data Sheet (SDS) "
        f"for the following chemical formulation.\n"
        f"OUTPUT LANGUAGE: Write ALL section titles and content in {target_lang}.\n\n"
        f"FORMULATION DATA:\n"
        f"  Product: {product_name}\n"
        f"  Ingredients & CAS Numbers (Section 3): {ingredients_sec3_str}\n"
        f"  GHS Signal Word: {signal_word}\n"
        f"  GHS Pictograms: {pictogram_codes_str}\n"
        f"  GHS Hazard Statements (from PubChem): {ghs_hazards_str}\n"
        f"  Physical & Chemical Properties (Section 9): {physical_props_str}\n"
        f"  Exposure Limits (Section 8): {exposure_limits_str}\n"
        f"  Carcinogen Registry Data (Section 11): {carcinogen_str}\n"
        f"  Transport Classification (Section 14): {transport_str}\n"
        f"  Storage & Thermal Hazards (Section 7): {storage_warning_str}\n"
        f"  Operating Hardware & Temperature: {state.hardware}\n"
        f"  PubChem GHS Data: {json.dumps(state.pubchem_data)}\n"
        f"  Compliance Audit Flags: {state.chemical_flags}\n"
        f"  Reflection Feedback (corrections): {state.reflection_notes}\n\n"
        "MANDATORY GHS SDS COMPLIANCE RULES:\n"
        f"1. Section 1 MUST begin with this notice, written in {target_lang}: 'DRAFT DOCUMENT: AI-GENERATED FOR REVIEW PURPOSES ONLY. "
        "NOT AN OFFICIAL SDS. Requires review by a qualified Certified Safety Professional (CSP) before operational use. "
        "Emergency Contact: [TO BE VERIFIED AND COMPLETED BY RESPONSIBLE PARTY].'\n"
        "2. Section 2 MUST list ALL applicable GHS hazard pictograms derived from the GHS Pictograms list above, "
        "state the GHS signal word provided, and explain mixture classification rules.\n"
        "3. Section 3 MUST use ONLY the Ingredients & CAS Numbers provided above. "
        "Do NOT add any other chemicals. Do NOT list exposure limits (PEL, TLV) in Section 3.\n"
        "4. Section 7 MUST include the Storage & Thermal Hazards content provided above.\n"
        "5. Section 8 MUST list the Exposure Limits provided above verbatim, do NOT invent ceiling limits not in the prompt. "
        "Include qualified PPE guidance.\n"
        "6. Section 9 MUST clearly distinguish component properties from mixture experimental properties.\n"
        "7. Section 11 MUST include Carcinogen Registry Data for ingredients present, do NOT mention unrelated chemicals.\n"
        "8. Section 13 MUST list RCRA codes ONLY for ingredients present in Section 3.\n"
        "9. Section 14 MUST state mixture transport classification.\n"
        f"10. Section 15 MUST cite statutory frameworks with reference to {target_region_spec}.\n"
        "11. Section 16 MUST state revision date, document version, and CSP draft disclaimer.\n"
        "12. Write short plain sentences. No markdown and no em dashes. If something is not in the data above "
        "(inventory listings, reporting duties, ratings, test results), say it has not been determined. "
        "Do not give any emergency telephone number.\n\n"
        f"Return ONLY a JSON array of exactly 16 objects, written in {target_lang}.\n"
        "Schema: [{\"section_number\": int (1-16), \"title\": \"string\", \"content\": \"detailed section text\"}]\n"
    )

    # =========================================================================
    # WORKFLOW STAGE: GHS SAFETY DATA SHEET (SDS) AUTHORING
    # Dual-Engine Hybrid Generation Pipeline:
    #   1. Authoritative Deterministic Engine: Synthesizes baseline text for all 16
    #      sections using hardcoded regulatory templates, CAS mappings, PubChem
    #      hazard statements, UN transport classifications, and RCRA codes.
    #   2. LLM Enrichment Engine: Ingests the baseline along with user input,
    #      target region, and reflection feedback critiques to produce nuanced,
    #      jurisdiction-tailored SDS sections in the requested language.
    #   3. Merge & Fail-Safe Fallback: Overlays generated sections onto deterministic
    #      baseline to ensure zero section omission.
    #   4. Jinja2 Presentation Rendering: Compiles the SDSDocument into clean HTML
    #      with embedded SVG pictograms and styling, ready for display or PDF export.
    # =========================================================================
    sections = None
    try:
        raw_json = await llm_chat(
            messages=[
                {
                    "role": "system",
                    "content": (
                        f"You are a Certified Safety Professional (CSP) and GHS SDS Author. "
                        f"Write all outputs in {target_lang} for {target_region_spec}. "
                        "Return JSON only. Never invent chemical properties, exposure ceilings, or CAS numbers not provided. "
                        "Only use data from the formulation context provided. Never mention chemicals not in Section 3."
                    )
                },
                {"role": "user", "content": prompt}
            ],
            json_mode=True
        )
        parsed = _parse_llm_sections(raw_json)
        if not parsed:
            logger.warning(f"[SDSAuthorAgent] The model reply ({len(raw_json)} characters) was not a full sheet. Using the plain sheet.")
        if parsed and len(parsed) >= 16:
            sections = parsed
        elif parsed and len(parsed) > 0:
            # Merge parsed sections over expert baseline
            sec_dict = {s.section_number: s for s in expert_sections}
            for s in parsed:
                sec_dict[s.section_number] = s
            sections = [sec_dict[i] for i in range(1, 17)]
    except Exception as e:
        logger.warning(f"[SDSAuthorAgent] LLM SDS generation note: {e}. Utilizing authoritative expert synthesis.")

    if not sections:
        sections = expert_sections

    sds_doc = SDSDocument(
        product_name=product_name,
        revision_date=datetime.datetime.now(datetime.timezone.utc).date().strftime("%B %d, %Y"),
        sections=sections,
        pictogram_codes=list(all_pictograms),
        signal_word=signal_word,
        standard=target_region_spec,
    )
    state.sds_document = sds_doc

    # Render Jinja2 HTML
    try:
        template_str = _SDS_TEMPLATE_STR
        if not template_str:
            template_str = "<html><body><h1>{{ sds.product_name }}</h1>{% for sec in sds.sections %}<h2>{{ sec.section_number }}. {{ sec.title }}</h2><p>{{ sec.content }}</p>{% endfor %}</body></html>"

        tpl = Template(template_str)
        pic_svgs = []
        for code in sds_doc.pictogram_codes:
            svg_content = load_pictogram_svg(code)
            if svg_content:
                pic_svgs.append(svg_content)

        warning_notes = []
        bw = getattr(state, "boundary_warnings", [])
        if bw:
            warning_notes.extend(bw)
        if state.reflection_notes:
            warning_notes.extend(state.reflection_notes)

        # Deduplicate warnings while preserving order
        seen = set()
        unique_notes = []
        for note in warning_notes:
            if note and note not in seen:
                seen.add(note)
                unique_notes.append(note)

        warning_msg = "\n• ".join(unique_notes) if unique_notes else None
        if warning_msg and not warning_msg.startswith("• "):
            warning_msg = "• " + warning_msg

        state.sds_html = tpl.render(
            sds=sds_doc,
            pictogram_svgs=pic_svgs,
            warning_banner=warning_msg
        )
    except Exception as e:
        logger.error(f"[SDSAuthorAgent] HTML rendering failed: {e}")
        state.sds_html = "<h3>The data sheet could not be displayed. Please try again.</h3>"

    duration = int((time.time() - start_time) * 1000)
    state.add_trace(
        agent="SDSAuthoringAgent",
        action="Write the data sheet",
        observation=f"Wrote {len(sds_doc.sections)} sections. Signal word: {signal_word}.",
        duration_ms=duration,
        status="success"
    )
    return state
