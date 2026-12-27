"""
ChemShield AI: rule-based quality score for a Safety Data Sheet.

Counts filled sections, listed chemicals, mentions of the regional rules and
action words. It does not check that the content is correct.
"""

import re
from typing import Any, ClassVar

from pydantic import BaseModel, Field


REGION_TERMS = {
    "US": ("osha", "tsca"),
    "EU": ("clp", "reach"),
    "CA": ("whmis", "canada"),
    "JP": ("jis", "japan"),
    "GB": ("gb clp", "uk"),
}


class EvaluationDimension(BaseModel):
    """One part of the score."""
    name: str
    score: float = Field(description="Score between 0.0 and 10.0")
    weight: float = Field(default=1.0)
    reasoning: str = ""


class JudgeEvaluationResult(BaseModel):
    """Combined score."""
    overall_score: float = Field(description="Normalized overall score between 0.0 and 10.0")
    passed_gate: bool
    dimensions: list[EvaluationDimension] = Field(default_factory=list)
    critique: str = ""


class SDSJudgeEvaluator:
    """Scores a data sheet with fixed rules. No model is called."""

    MANDATORY_SECTIONS: ClassVar[list[str]] = [
        "section_1_identification",
        "section_2_hazard_identification",
        "section_3_composition",
        "section_4_first_aid",
        "section_5_fire_fighting",
        "section_6_accidental_release",
        "section_7_handling_storage",
        "section_8_exposure_controls",
        "section_9_physical_chemical_properties",
        "section_10_stability_reactivity",
        "section_11_toxicological_information",
        "section_12_ecological_information",
        "section_13_disposal_considerations",
        "section_14_transport_information",
        "section_15_regulatory_information",
        "section_16_other_information",
    ]

    @classmethod
    def evaluate_sds_structural(cls, sds_dict: dict[str, Any]) -> EvaluationDimension:
        """
        Deterministic structural evaluation ensuring all 16 GHS mandatory sections
        are present and populated with substantive content.
        """
        present = sum(1 for sec in cls.MANDATORY_SECTIONS if len(sds_dict.get(sec, "").strip()) > 20)
        score = (present / len(cls.MANDATORY_SECTIONS)) * 10.0
        return EvaluationDimension(
            name="GHS Section Completeness",
            score=round(score, 2),
            weight=1.5,
            reasoning=f"{present} of {len(cls.MANDATORY_SECTIONS)} mandatory GHS sections populated substantively.",
        )

    @classmethod
    def evaluate_regulatory_faithfulness(
        cls,
        chemical_flags: list[dict[str, Any]],
        sds_exposure_text: str,
    ) -> EvaluationDimension:
        """
        Checks that each chemical is named in Section 8. Limit values are not compared.
        """
        if not chemical_flags:
            return EvaluationDimension(
                name="Chemicals in Section 8",
                score=10.0,
                weight=2.0,
                reasoning="No chemical ingredients requiring PEL verification.",
            )

        matched = 0
        total = len(chemical_flags)
        for flag in chemical_flags:
            chem_name = flag.get("chemical_name", "")
            if chem_name.lower() in sds_exposure_text.lower():
                matched += 1

        score = (matched / total) * 10.0 if total > 0 else 10.0
        return EvaluationDimension(
            name="Chemicals in Section 8",
            score=round(score, 2),
            weight=2.0,
            reasoning=f"{matched} of {total} chemicals named in exposure controls.",
        )

    @classmethod
    def evaluate_regional_nomenclature(
        cls,
        sds_dict: dict[str, Any],
        target_jurisdiction: str = "US",
    ) -> EvaluationDimension:
        """
        Looks for a mention of the regional rules. This is not a compliance check.
        """
        sec_15 = sds_dict.get("section_15_regulatory_information", "").lower()
        sec_1 = sds_dict.get("section_1_identification", "").lower()
        combined = f"{sec_1} {sec_15}"

        terms = REGION_TERMS.get(target_jurisdiction, ())
        found = any(re.search(rf"\b{term}\b", combined) for term in terms)
        score = 10.0 if found else 8.0
        reasoning = (
            f"Section 1 or 15 mentions the {target_jurisdiction} rules."
            if found else f"Section 1 or 15 does not mention the {target_jurisdiction} rules."
        )

        return EvaluationDimension(
            name="Regional Rules Mentioned",
            score=score,
            weight=1.0,
            reasoning=reasoning,
        )

    @classmethod
    def evaluate_safety_clarity(cls, sds_dict: dict[str, Any]) -> EvaluationDimension:
        """
        Evaluates definitive, actionable phrasing in emergency response sections.
        """
        action_keywords = ["immediately", "flush", "evacuate", "wear", "avoid", "rinse", "seek"]
        first_aid = sds_dict.get("section_4_first_aid", "").lower()
        accidental = sds_dict.get("section_6_accidental_release", "").lower()
        combined = f"{first_aid} {accidental}"

        count = sum(1 for kw in action_keywords if kw in combined)
        score = min(10.0, round((count / len(action_keywords)) * 10.0 + 2.0, 2))

        return EvaluationDimension(
            name="Tone & Safety Clarity",
            score=score,
            weight=1.0,
            reasoning=f"Identified {count} actionable emergency directive phrasing keywords.",
        )

    @classmethod
    def run_full_rubric(
        cls,
        sds_dict: dict[str, Any],
        chemical_flags: list[dict[str, Any]],
        target_jurisdiction: str = "US",
        minimum_gate_score: float = 8.5,
    ) -> JudgeEvaluationResult:
        """Score a sheet. The chemical check is left out when no chemicals are given."""
        d1 = cls.evaluate_sds_structural(sds_dict)
        d2 = cls.evaluate_regulatory_faithfulness(chemical_flags, sds_dict.get("section_8_exposure_controls", ""))
        d3 = cls.evaluate_regional_nomenclature(sds_dict, target_jurisdiction)
        d4 = cls.evaluate_safety_clarity(sds_dict)

        dimensions = [d1, d2, d3, d4] if chemical_flags else [d1, d3, d4]
        total_weight = sum(d.weight for d in dimensions)
        weighted_sum = sum(d.score * d.weight for d in dimensions)
        overall_score = round(weighted_sum / total_weight, 2) if total_weight > 0 else 0.0

        passed_gate = overall_score >= minimum_gate_score

        return JudgeEvaluationResult(
            overall_score=overall_score,
            passed_gate=passed_gate,
            dimensions=dimensions,
            critique=f"Overall evaluation score {overall_score}/10. Gate passed: {passed_gate}.",
        )
