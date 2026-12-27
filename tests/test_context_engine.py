"""
ChemShield AI L3 - Unit Tests for Context Engineering Engine.

Tests DecisionLedger, state compression, bounding constraints, and context pruning.
"""

import unittest

from src.context.engine import ContextCompactor, DecisionLedger
from src.core.models import (
    ChemicalFlag,
    CompressedDossier,
    GHSProfile,
    HardwareFlag,
)


class TestContextEngine(unittest.TestCase):
    """Test suite for Context Engineering compactor and decision ledger."""

    def test_decision_ledger_records_and_retrieves_entries(self) -> None:
        """Arrange & Act: Record decisions into ledger."""
        ledger = DecisionLedger()
        ledger.record_decision(
            agent="supervisor",
            action="extraction",
            rationale="Extracted 2 chemicals",
            inputs={"text": "Formula A"},
            outputs={"chemicals": ["Benzene", "Water"]},
        )
        ledger.record_decision(
            agent="chemical_auditor",
            action="lookup",
            rationale="Benzene non-compliant",
            guardrail_override=True,
        )

        entries = ledger.get_entries()
        self.assertEqual(len(entries), 2)
        self.assertEqual(entries[0].action, "extraction")
        self.assertTrue(entries[1].guardrail_override)

        summary_trace = ledger.get_summary_trace()
        self.assertEqual(len(summary_trace), 2)
        self.assertIn("[GUARDRAIL OVERRIDE]", summary_trace[1])

    def test_context_compactor_creates_bounded_dossier(self) -> None:
        """Arrange & Act: Compact state into CompressedDossier."""
        chemicals = [
            ChemicalFlag(
                chemical_name="Benzene",
                is_compliant=False,
                status="NON_COMPLIANT",
                detected_concentration="6%",
                regulatory_limit="1 ppm TWA",
                source_citation="OSHA Table Z-1",
                retrieval_source="master_chemical_database",
            )
        ]
        hardware = [
            HardwareFlag(
                equipment_name="Borosilicate Glass Beaker",
                target_temperature_celsius=50.0,
                max_safe_temperature_celsius=500.0,
                is_safe=True,
                status="SAFE",
            )
        ]
        ghs = {
            "Benzene": GHSProfile(
                chemical_name="Benzene",
                cas_number="71-43-2",
                signal_word="DANGER",
                pictograms=["GHS02", "GHS08"],
                hazard_statements=["H225", "H350"],
            )
        }

        dossier: CompressedDossier = ContextCompactor.compact(
            user_input="Formula A-1: 94% Water, 6% Benzene.",
            chemicals=chemicals,
            hardware=hardware,
            ghs_profiles=ghs,
            overall_status="REJECTED",
            decisions=[],
        )

        self.assertEqual(dossier.overall_status, "REJECTED")
        self.assertEqual(len(dossier.chemicals_evaluated), 1)

        formatted = ContextCompactor.format_dossier_for_author(dossier, max_chars=1000)
        self.assertIn("COMPLIANCE AUDIT DOSSIER", formatted)
        self.assertIn("Benzene", formatted)
        self.assertIn("Borosilicate Glass Beaker", formatted)
        self.assertLessEqual(len(formatted), 1100)


if __name__ == "__main__":
    unittest.main()
