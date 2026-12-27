import json
import re
import time

import src.infrastructure.llm_client as _llm_client
from src.agents.agentic import run_agent_loop
from src.agents.chemical_agent import run_chemical_agent
from src.agents.hardware_agent import run_hardware_agent
from src.agents.intelligence_agent import run_intelligence_agent
from src.agents.reflection_agent import run_reflection_agent
from src.agents.sds_author_agent import run_sds_author_agent
from src.core.boiling import check_boiling
from src.core.constants import BOILING_POINTS_CELSIUS, CAS_TO_NAME
from src.core.logger import logger
from src.core.models import (
    AgentRunResult,
    ComplianceReport,
    ExtractedChemical,
    ExtractedHardware,
    PipelineMetrics,
)
from src.core.state import AgentState
from src.infrastructure.cache import (
    get_osha_limits,
    get_pubchem_cache,
    get_semantic_cache,
    get_summary_cache,
    set_semantic_cache,
    set_summary_cache,
)
from src.infrastructure.llm_client import chat as llm_chat
from src.utils.validator import (
    fuzzy_match_hardware,
    validate_and_correct_chemicals,
    validate_physical_boundaries,
)

# Compiled regex: CAS Registry Number format (e.g., 71-43-2, 7664-93-9)
_CAS_NUMBER_PATTERN = re.compile(r'^\d{2,7}-\d{2}-\d$')


def _resolve_cas_to_name(raw_name: str) -> str:
    """
    Resolve a CAS Registry Number to its IUPAC/common chemical name.

    If the input matches CAS number format (e.g., '71-43-2'), look it up in
    the CAS_TO_NAME mapping derived from MASTER_CHEMICAL_DATABASE.
    If not found in the master map, return the original string unchanged.

    This allows users to enter CAS numbers directly in the input field, 
    they will be silently resolved to the chemical name for processing.

    Args:
        raw_name: Chemical name string that may be a CAS number.

    Returns:
        Resolved chemical name, or original string if no CAS match.
    """
    stripped = raw_name.strip()
    if _CAS_NUMBER_PATTERN.match(stripped):
        resolved = CAS_TO_NAME.get(stripped)
        if resolved:
            logger.info(f"[Supervisor] CAS number '{stripped}' resolved to '{resolved}'")
            return resolved.title()
    return raw_name


async def _extract_entities(text: str) -> tuple[list[ExtractedChemical], list[ExtractedHardware], bool]:
    """
    Extract chemical entities and hardware items from unstructured formulation text.

    Uses a bounded JSON repair loop (max 2 attempts) to handle LLM output failures.
    After extraction, resolves any CAS numbers in chemical names to proper names.

    Args:
        text: Raw formulation input text from the user.

    Returns:
        Tuple of (chemicals, hardware, extraction_ok).
        extraction_ok is False if both attempts failed.
    """
    schema = {
        "chemicals": [{"name": "string (chemical name or CAS number)", "concentration": "string (e.g. '6%' or '300 ppm') or null"}],
        "hardware":  [{"name": "string", "target_temperature_celsius": "float or null"}],
    }
    prompt = (
        "Extract all chemicals (by name OR CAS number), concentrations, containers, and temperatures from the text below.\n"
        "If a CAS number is given (e.g., 71-43-2), use it as the chemical name, it will be resolved automatically.\n"
        f"Return ONLY valid JSON matching this schema: {json.dumps(schema)}\n\nText:\n{text}"
    )
    # Bounded repair loop for JSON parsing
    for attempt in range(2):
        try:
            raw = await llm_chat(
                messages=[
                    {"role": "system", "content": "You are a precise chemical entity extractor. Return JSON only."},
                    {"role": "user",   "content": prompt if attempt == 0 else f"{prompt}\n\nPrevious attempt failed JSON parsing. Output strictly valid JSON."}
                ],
                json_mode=True,
            )
            data = json.loads(raw)
            chems = []
            for c in data.get("chemicals", []):
                if not c.get("name"):
                    continue
                # Resolve CAS numbers to chemical names (edge case: user inputs CAS directly)
                resolved_name = _resolve_cas_to_name(c["name"])
                chems.append(ExtractedChemical(name=resolved_name, concentration=c.get("concentration")))
            hws = []
            for h in data.get("hardware", []):
                if not h.get("name"):
                    continue
                try:
                    temp_val = h.get("target_temperature_celsius")
                    temp_val = float(temp_val) if temp_val is not None else None
                except (ValueError, TypeError):
                    temp_val = None
                hws.append(ExtractedHardware(name=h["name"], target_temperature_celsius=temp_val))
            return chems, hws, True
        except Exception as e:
            logger.warning(f"[Supervisor] Entity extraction attempt {attempt + 1} failed ({type(e).__name__}): {e}")

    return [], [], False


# Compiled regex patterns
_SENTENCE_SPLIT_PATTERN = re.compile(r'(?<=[.!?])\s+')


def _evaluate_summary_quality(summary: str) -> float:
    """Return 1.0 if summary is a single sentence with no bullets or newlines, else 0.0."""
    summary = summary.strip()
    if not summary or "\n" in summary:
        return 0.0
    if any(b in summary for b in ["* ", "- ", "\u2022 "]):
        return 0.0
    sentences = [s for s in _SENTENCE_SPLIT_PATTERN.split(summary) if s.strip()]
    return 1.0 if len(sentences) == 1 else 0.0


async def run_supervisor(
    user_input: str,
    intent: str = "audit",
    region: str = "US",
    language: str = "en"
) -> AgentRunResult:
    """
    Supervisor Agent Orchestrator.
    Manages state, dispatches model-mediated tool choices, handles reflection loops,
    and packages final AgentRunResult.
    """
    start_time = time.time()
    logger.info(f"[Supervisor] Initializing ChemShield AI workflow (intent='{intent}', region='{region}', lang='{language}')")

    # =========================================================================
    # WORKFLOW STAGE 0: FAST-PATH SEMANTIC & SHA-256 CACHE LOOKUP
    # Checks SQLite input_cache for an exact or semantic match.
    # If the user previously ran an audit and now requests an SDS ('audit_and_sds' or 'sds'),
    # the supervisor upgrades the cached record directly without re-running entity checks.
    # =========================================================================
    cached = get_semantic_cache(user_input, intent=intent, region=region, language=language)
    if not cached and intent in ("full", "sds", "audit_and_sds"):
        cached = get_semantic_cache(user_input, intent="audit", region=region, language=language)

    if cached:
        result = AgentRunResult.model_validate(cached)
        # If user requested SDS ('full'/'sds') but cache only has audit without SDS, upgrade entry using cached data
        if intent in ("full", "sds", "audit_and_sds") and not result.sds_html:
            logger.info("[Supervisor] Semantic cache HIT for compliance audit! Reusing audit data to generate SDS directly...")
            state = AgentState(user_input=user_input, intent=intent, region=region, language=language)
            comp = result.compliance_report
            state.chemical_flags = comp.chemical_flags
            state.hardware_flags = comp.hardware_flags
            state.overall_status = comp.overall_approval_status
            state.trace = result.trace

            state.chemicals = [ExtractedChemical(name=f.chemical_name, concentration=f.detected_concentration) for f in comp.chemical_flags]
            state.hardware = [ExtractedHardware(name=f.equipment_name, target_temperature_celsius=f.target_temperature_celsius) for f in comp.hardware_flags]

            for c in state.chemicals:
                p_data = get_pubchem_cache(c.name)
                if p_data:
                    state.pubchem_data[c.name] = p_data

            # SDS Authoring and Reflection quality gate loop
            await run_sds_author_agent(state)
            await run_reflection_agent(state)

            while not state.reflection_passed and state.reflection_iterations < 2:
                state.reflection_iterations += 1
                logger.info(f"[Supervisor] Reflection iteration {state.reflection_iterations}: Retrying SDS Authoring Agent...")
                await run_sds_author_agent(state)
                await run_reflection_agent(state)

            total_latency = round(time.time() - start_time, 3)
            result.trace = state.trace
            result.sds_document = state.sds_document
            result.sds_html = state.sds_html
            result.reflection_passed = state.reflection_passed
            result.reflection_iterations = state.reflection_iterations
            result.total_latency_seconds = total_latency

            try:
                set_semantic_cache(user_input, result.model_dump_json(), intent=intent, region=region, language=language)
                logger.info("[Supervisor] Successfully upgraded cached audit entry with generated SDS.")
            except Exception as e:
                logger.warning(f"[Supervisor] Could not update cache: {e}")

            return result
        else:
            logger.info("[Supervisor] Cache HIT! Returning a saved result.")
            result.total_latency_seconds = round(time.time() - start_time, 3)
            result.compliance_report.cache_status = "SQLite Semantic Cache Hit"
            return result

    # =========================================================================
    # WORKFLOW STAGE 1: BLACKBOARD INITIALIZATION & ENTITY EXTRACTION
    # 1. Instantiates the AgentState blackboard (shared cross-agent state).
    # 2. Uses LLM with JSON repair loop to extract chemicals, concentrations, containers, and temperatures.
    # 3. Normalizes CAS Registry Numbers, validates concentrations, and checks physical boundaries.
    # =========================================================================
    state = AgentState(user_input=user_input, intent=intent, region=region, language=language)

    # Step 1: Entity Extraction & Validation
    # Extracts chemicals, containers, and temperatures using LLM with JSON repair loop.
    chems, hws, extraction_ok = await _extract_entities(user_input)

    if not extraction_ok or (not chems and not hws):
        logger.error("[Supervisor] Entity extraction failed or produced no entities. Cannot produce a reliable verdict.")
        state.add_trace(
            agent="Supervisor",
            action="Read your note",
            observation="No chemicals or equipment found.",
            duration_ms=int((time.time() - start_time) * 1000),
            status="error"
        )
        empty_metrics = PipelineMetrics(
            rag_context_relevancy=0.0,
            agent_tool_call_success_rate=0.0,
            llm_instruction_following=0.0,
            total_latency=round(time.time() - start_time, 3)
        )
        comp_report = ComplianceReport(
            chemical_flags=[],
            hardware_flags=[],
            overall_approval_status="REVIEW_REQUIRED",
            summary=(
                "No chemicals or equipment were found. Add names, amounts or containers, or ask an expert to check."
                if extraction_ok else
                "Your note could not be read because the language model did not answer. Please try again."
            ),
            metrics=empty_metrics,
            correction_notes=[],
            boundary_warnings=[],
            cache_status="Extraction Failure: Early Exit",
            llm_provider_used=str(_llm_client.LAST_PROVIDER_USED)
        )
        return AgentRunResult(
            compliance_report=comp_report,
            sds_document=None,
            sds_html=None,
            trace=state.trace,
            reflection_passed=False,
            reflection_iterations=0,
            total_latency_seconds=round(time.time() - start_time, 3)
        )

    chem_tuples = [(c.name, c.concentration or "") for c in chems]
    corrected_tuples, corr_notes = validate_and_correct_chemicals(chem_tuples)
    state.chemicals = [ExtractedChemical(name=c[0], concentration=c[1]) for c in corrected_tuples]

    hw_tuples = []
    for h in hws:
        c_hw = fuzzy_match_hardware(h.name)
        hw_tuples.append((c_hw, h.target_temperature_celsius))
    state.hardware = [ExtractedHardware(name=h[0], target_temperature_celsius=h[1]) for h in hw_tuples]

    logger.info(f"[Supervisor] Extracted {len(state.chemicals)} chemical(s): {[f'{c.name} ({c.concentration})' for c in state.chemicals]}, {len(state.hardware)} hardware item(s): {[f'{h.name} ({h.target_temperature_celsius}C)' for h in state.hardware]}")

    # Physical boundary warnings
    boundary_warnings = validate_physical_boundaries(
        [(c.name, c.concentration or "") for c in state.chemicals],
        [(h.name, h.target_temperature_celsius) for h in state.hardware]
    )
    if boundary_warnings:
        logger.warning(f"[Supervisor] Boundary warnings: {boundary_warnings}")

    state.add_trace(
        agent="Supervisor",
        action="Read your note",
        observation=f"Chemicals found: {len(state.chemicals)}. Equipment found: {len(state.hardware)}.",
        duration_ms=int((time.time() - start_time) * 1000),
        status="success"
    )

    # =========================================================================
    # WORKFLOW STAGE 2: AGENT INVESTIGATION (plan, act, observe)
    # The model chooses tools and arguments and follows up on what it finds.
    # Any listed item it did not audit is audited afterwards, so the verdict
    # never depends on the model choosing to check something.
    # =========================================================================
    findings = await run_agent_loop(state)
    if findings["wants_sds"]:
        intent = state.intent = "full"

    audited = {f.chemical_name.lower() for f in state.chemical_flags}
    if state.chemicals and any(c.name.lower() not in audited for c in state.chemicals):
        await run_chemical_agent(state)
        state.add_trace(agent="Supervisor", action="Extra chemical check",
                        observation="Ran the checks the agent had not completed.",
                        status="warning", action_source="guardrail_override")
    checked = {f.equipment_name.lower() for f in state.hardware_flags}
    if state.hardware and any(h.name.lower() not in checked for h in state.hardware):
        await run_hardware_agent(state)
        state.add_trace(agent="Supervisor", action="Extra equipment check",
                        observation="Ran the checks the agent had not completed.",
                        status="warning", action_source="guardrail_override")
    if any(c.name.lower().strip() not in state.pubchem_data for c in state.chemicals):
        await run_intelligence_agent(state)

    # =========================================================================
    # WORKFLOW STAGE 3: SAFETY VERDICT SYNTHESIS (FAIL-CLOSED LOGIC)
    # 1. Detects physical boiling hazards (see src/core/boiling.py).
    # 2. Aggregates all chemical and hardware flags.
    # 3. Applies fail-closed tri-state verdict policy:
    #      - REJECTED: Any NON_COMPLIANT chemical, UNSAFE hardware, or boiling hazard.
    #      - REVIEW_REQUIRED: Missing hardware, UNKNOWN chemical, unit mismatch, or vapour from a weak solution.
    #      - APPROVED: All chemicals compliant and hardware thermally verified safe.
    # =========================================================================
    boiling_points = dict(BOILING_POINTS_CELSIUS)
    for c in state.chemicals:
        name = c.name.lower().strip()
        if name not in boiling_points:
            bp = (get_osha_limits(f"{c.name}_{region}") or {}).get("boiling_point")
            if bp is not None:
                boiling_points[name] = bp

    boiling_hazards = []
    vapour_reviews = []
    for hw in state.hardware:
        target_temp = hw.target_temperature_celsius
        if target_temp is not None:
            hazards, reviews = check_boiling(state.chemicals, target_temp, boiling_points)
            boiling_hazards += [f"{text} in {hw.name}" for _, text in hazards]
            vapour_reviews += [f"{text} ({hw.name})" for _, text in reviews]
    boundary_warnings = boundary_warnings + vapour_reviews

    missing_hardware = len(state.hardware) == 0

    UNSAFE_STATUSES = {"NON_COMPLIANT", "UNSAFE"}
    REVIEW_STATUSES = {"UNKNOWN", "REVIEW_REQUIRED"}

    all_chem_statuses = {f.status for f in state.chemical_flags}
    all_hw_statuses   = {f.status for f in state.hardware_flags}
    all_statuses      = all_chem_statuses | all_hw_statuses

    if (UNSAFE_STATUSES & all_statuses) or boiling_hazards:
        state.overall_status = "REJECTED"
    elif (REVIEW_STATUSES & all_statuses) or missing_hardware or vapour_reviews:
        state.overall_status = "REVIEW_REQUIRED"
    else:
        state.overall_status = "APPROVED"

    # The agent may tighten a verdict, never loosen it.
    if findings["needs_review"] and state.overall_status == "APPROVED":
        state.overall_status = "REVIEW_REQUIRED"

    logger.info(f"[Supervisor] Safety Verdict calculated: '{state.overall_status}' ({len(state.chemical_flags)} chemical flags, {len(state.hardware_flags)} hardware flags)")

    violation_notes = (
        # Only proven violations (NON_COMPLIANT or UNSAFE) get the "over the limit" message.
        # REVIEW_REQUIRED and UNKNOWN are uncertainty states, not proven violations.
        [f"{f.chemical_name}: {f.detected_concentration} is over the limit of {f.regulatory_limit}" for f in state.chemical_flags if f.status == "NON_COMPLIANT"] +
        [f"{f.chemical_name}: could not be checked, so a safety professional should review it" for f in state.chemical_flags if f.status in ("UNKNOWN", "REVIEW_REQUIRED")] +
        [f"{f.equipment_name}: {f.target_temperature_celsius}°C is above its maximum of {f.max_safe_temperature_celsius}°C" for f in state.hardware_flags if f.status == "UNSAFE"] +
        [f"{f.equipment_name}: its temperature rating could not be checked" for f in state.hardware_flags if f.status == "REVIEW_REQUIRED" and f.target_temperature_celsius is not None] +
        [f"{f.equipment_name}: no temperature was given" for f in state.hardware_flags if f.target_temperature_celsius is None] +
        boiling_hazards +
        vapour_reviews +
        findings["concerns"]
    )

    if missing_hardware:
        violation_notes.append("No container was named, so only the chemicals were checked.")

    llm_summary_input = (
        "Violations found:\n" + "\n".join(f"- {n}" for n in violation_notes)
        if violation_notes else
        "No violations found. All safety checks passed."
    )

    # =========================================================================
    # WORKFLOW STAGE 4: EXECUTIVE SAFETY SUMMARY GENERATION
    # Produces a single authoritative, audit-ready sentence explaining findings.
    # Cached in summary_cache table to eliminate redundant LLM calls.
    # =========================================================================
    cached_summary = get_summary_cache(violation_notes)
    if cached_summary:
        logger.info("[Supervisor] Summary Cache HIT! Reusing safety summary.")
        summary = cached_summary
    else:
        logger.info("[Supervisor] Generating safety summary via LLM...")
        try:
            summary = await llm_chat(
                messages=[
                    {"role": "system", "content": (
                        "You are a lab safety officer. Summarise the safety findings in ONE short sentence "
                        "of plain everyday English, without em dashes."
                    )},
                    {"role": "user", "content": llm_summary_input}
                ]
            )
        except Exception as e:
            logger.warning(f"[Supervisor] Summary unavailable: {e}")
            summary = ""
        if summary:
            set_summary_cache(violation_notes, summary)
        else:
            summary = ". ".join(violation_notes[:3]) + "." if violation_notes else "No problems were found."

    # =========================================================================
    # WORKFLOW STAGE 5: GHS SDS AUTHORING & REFLECTION QUALITY AUDIT LOOP
    # Triggered when intent is 'full', 'sds', or 'audit_and_sds'.
    # 1. SDSAuthorAgent: Generates 16 standard GHS sections tailored to region & language.
    # 2. ReflectionAgent: Audits 9 deterministic compliance gates (CAS, PPE, UN transport, RCRA).
    # 3. Auto-correction: Retries up to 2 times feeding failure notes back to author.
    # =========================================================================
    if intent in ("full", "sds", "audit_and_sds"):
        logger.info("[Supervisor] Intent includes GHS SDS. Dispatching SDSAuthorAgent & Reflection...")
        await run_sds_author_agent(state)
        await run_reflection_agent(state)

        while not state.reflection_passed and state.reflection_iterations < 2:
            state.reflection_iterations += 1
            logger.info(f"[Supervisor] Reflection iteration {state.reflection_iterations}: Retrying SDS Authoring Agent...")
            await run_sds_author_agent(state)
            await run_reflection_agent(state)

        if not state.reflection_passed and state.overall_status == "APPROVED":
            logger.warning("[Supervisor] SDS Reflection audit failed after max retries. Setting overall verdict to REVIEW_REQUIRED.")
            state.overall_status = "REVIEW_REQUIRED"
    else:
        logger.info("[Supervisor] Intent is 'audit'. Skipping SDS Authoring & Reflection loop (~1s fast finish).")

    # =========================================================================
    # WORKFLOW STAGE 6: METRICS COMPUTATION & CACHE COMMIT
    # Computes genuine empirical quality metrics:
    #   - RAG context relevancy (proportion of flags backed by regulatory RAG / DB)
    #   - MCP tool call success rate (successful stdio round-trips)
    #   - LLM instruction following score (format, single-sentence constraint)
    #   - Total pipeline latency in seconds
    # Commits the result to the SQLite cache to accelerate future identical runs.
    # =========================================================================
    total_latency = time.time() - start_time

    # Real metric computation
    rag_hits = sum(1 for f in state.chemical_flags if f.source_citation and "Web search" not in f.source_citation)
    rag_relevancy = rag_hits / len(state.chemical_flags) if state.chemical_flags else 1.0

    # BUG-6 fix: Count MCP transport successes from hardware_flags data (not trace.status strings).
    # A hardware check that finds UNSAFE equipment is a SUCCESSFUL MCP transport call.
    # Only count hardware checks that had actual MCP transport attempts.
    mcp_attempts = sum(1 for step in state.trace if "FastMCP" in step.action)
    # MCP success = transport reached the server (even if domain result was UNSAFE/domain error)
    mcp_successes = sum(
        1 for step in state.trace
        if "FastMCP" in step.action and step.status in ("success", "warning")
    )
    # When mcp_attempts == 0, no hardware was specified in the formulation.
    # This is "N/A", not a failure. Default to 1.0 (perfect) to avoid
    # falsely penalizing the metric when hardware checks were not required.
    mcp_rate = (mcp_successes / mcp_attempts) if mcp_attempts > 0 else 1.0

    llm_score = _evaluate_summary_quality(summary)

    metrics = PipelineMetrics(
        rag_context_relevancy=round(rag_relevancy, 2),
        agent_tool_call_success_rate=round(mcp_rate, 2),
        llm_instruction_following=llm_score,
        total_latency=round(total_latency, 3)
    )

    comp_report = ComplianceReport(
        chemical_flags=state.chemical_flags,
        hardware_flags=state.hardware_flags,
        overall_approval_status=state.overall_status,
        summary=summary,
        metrics=metrics,
        correction_notes=corr_notes,
        boundary_warnings=boundary_warnings,
        cache_status="Multi-Agent Pipeline Run",
        agent_recommendations=findings["recommendations"],
        agent_concerns=findings["concerns"],
        verified_alternatives=findings["verified_alternatives"],
        llm_provider_used=str(_llm_client.LAST_PROVIDER_USED)
    )

    result = AgentRunResult(
        compliance_report=comp_report,
        sds_document=state.sds_document,
        sds_html=state.sds_html,
        trace=state.trace,
        reflection_passed=state.reflection_passed,
        reflection_iterations=state.reflection_iterations,
        total_latency_seconds=total_latency
    )

    try:
        set_semantic_cache(user_input, result.model_dump_json(), intent=intent, region=region, language=language)
        logger.info("[Supervisor] Successfully saved run result to SQLite cache.")
    except Exception as e:
        logger.warning(f"[Supervisor] Could not cache result: {e}")

    return result

