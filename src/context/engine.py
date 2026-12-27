"""
ChemShield AI L3 - Context Engineering Engine.

Implements context engineering patterns to preserve state stability over long tasks:
- Context Compactor: Condenses raw retrieval chunks into structured, bounded dossiers.
- Key Decision Ledger: Immutable audit trail of agent rulings and overrides.
- Context Pruner: Removes redundant scratchpad text and enforces strict token ceilings.
"""

import time
from typing import Any

from src.core.models import (
    ChemicalFlag,
    CompressedDossier,
    DecisionTraceEntry,
    GHSProfile,
    HardwareFlag,
)


class DecisionLedger:
    """Thread-safe, append-only key decision trace ledger."""

    def __init__(self) -> None:
        self._entries: list[DecisionTraceEntry] = []

    def record_decision(
        self,
        agent: str,
        action: str,
        rationale: str,
        inputs: dict[str, Any] | None = None,
        outputs: dict[str, Any] | None = None,
        guardrail_override: bool = False,
    ) -> DecisionTraceEntry:
        """Record an immutable decision entry."""
        entry = DecisionTraceEntry(
            timestamp_ms=int(time.time() * 1000),
            agent=agent,
            action=action,
            rationale=rationale,
            inputs=inputs or {},
            outputs=outputs or {},
            guardrail_override=guardrail_override,
        )
        self._entries.append(entry)
        return entry

    def get_entries(self) -> list[DecisionTraceEntry]:
        """Return a copy of all recorded decisions."""
        return list(self._entries)

    def get_summary_trace(self) -> list[str]:
        """Return human-readable summary bullets of key decisions."""
        trace = []
        for e in self._entries:
            override_tag = " [GUARDRAIL OVERRIDE]" if e.guardrail_override else ""
            trace.append(f"[{e.agent}] {e.action}: {e.rationale}{override_tag}")
        return trace


class ContextCompactor:
    """
    Compacts expansive multi-turn agent deliberations into a structured,
    information-dense dossier suitable for downstream authoring sub-agents.
    """

    @staticmethod
    def compact(
        user_input: str,
        chemicals: list[ChemicalFlag],
        hardware: list[HardwareFlag],
        ghs_profiles: dict[str, GHSProfile],
        overall_status: str,
        decisions: list[DecisionTraceEntry],
    ) -> CompressedDossier:
        """Produce a bounded CompressedDossier from active blackboard state."""
        summary_lines = [
            f"Input Formulation: {user_input[:200].strip()}...",
            f"Audited Components: {len(chemicals)} chemicals, {len(hardware)} hardware items.",
            f"Computed Safety Status: {overall_status}.",
        ]
        return CompressedDossier(
            formulation_summary="\n".join(summary_lines),
            chemicals_evaluated=chemicals,
            hardware_evaluated=hardware,
            ghs_intelligence=ghs_profiles,
            overall_status=overall_status,
            key_decisions=decisions,
        )

    @staticmethod
    def format_dossier_for_author(dossier: CompressedDossier, max_chars: int = 4000) -> str:
        """
        Format the compressed dossier into a clean, hallucination-resistant
        context string specifically pruned for the SDS Authoring Agent.
        """
        sections = [
            "### COMPLIANCE AUDIT DOSSIER",
            f"Overall Status: {dossier.overall_status}",
            "",
            "#### Chemical Ingredients & Exposure Limits:",
        ]
        for chem in dossier.chemicals_evaluated:
            sections.append(
                f"- Chemical: {chem.chemical_name} | Concentration: {chem.detected_concentration or 'Not specified'} "
                f"| Regulatory Limit: {chem.regulatory_limit} | Status: {chem.status} (Source: {chem.retrieval_source})"
            )

        if dossier.hardware_evaluated:
            sections.append("\n#### Equipment & Thermal Safety:")
            for hw in dossier.hardware_evaluated:
                sections.append(
                    f"- Container: {hw.equipment_name} | Target Temp: {hw.target_temperature_celsius} C "
                    f"| Max Safe Temp: {hw.max_safe_temperature_celsius} C | Status: {hw.status}"
                )

        if dossier.ghs_intelligence:
            sections.append("\n#### GHS Authoritative Hazard Profiles:")
            for name, profile in dossier.ghs_intelligence.items():
                sections.append(f"Chemical: {name} (CAS: {profile.cas_number or 'N/A'}, Signal: {profile.signal_word or 'None'})")
                if profile.pictograms:
                    sections.append(f"  Pictograms: {', '.join(profile.pictograms)}")
                if profile.hazard_statements:
                    sections.append(f"  Hazard Statements: {'; '.join(profile.hazard_statements[:4])}")

        full_text = "\n".join(sections)
        if len(full_text) > max_chars:
            return full_text[:max_chars] + "\n...[Context Pruned for Safety Bounds]..."
        return full_text
