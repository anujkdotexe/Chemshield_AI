"""
ChemShield AI L3 - Unit Tests for Systematic Evaluation & LLM-as-Judge Suite.

Tests structural GHS completeness, regulatory faithfulness, regional nomenclature,
pairwise bias-counterbalanced evaluation, and CI/CD regression gates.
"""

import unittest

from src.evals.judge import (
    JudgeEvaluationResult,
    PairwiseComparisonResult,
    SDSJudgeEvaluator,
)


class TestEvaluatorSuite(unittest.TestCase):
    """Test suite for LLM-as-a-judge rubrics and regression gates."""

    def setUp(self) -> None:
        """Create sample mock SDS dictionary."""
        self.mock_sds = {
            "section_1_identification": "Product: Lab Reagent Solution. OSHA HazCom Standard 2012.",
            "section_2_hazard_identification": "Classification: Flammable Liquid Category 2. Signal Word: DANGER.",
            "section_3_composition": "Ethanol 10%, Water 90%.",
            "section_4_first_aid": "Flush skin immediately with copious water. Eye contact: rinse thoroughly.",
            "section_5_fire_fighting": "Use water spray, dry chemical, carbon dioxide.",
            "section_6_accidental_release": "Evacuate personnel immediately. Avoid breathing vapors.",
            "section_7_handling_storage": "Keep container tightly closed in a cool, dry place.",
            "section_8_exposure_controls": "Occupational Exposure Limits: Ethanol PEL 1000 ppm TWA.",
            "section_9_physical_chemical_properties": "Liquid solution, clear color, boiling point 85C.",
            "section_10_stability_reactivity": "Stable under ambient conditions. Avoid strong oxidizers.",
            "section_11_toxicological_information": "Acute toxicity oral LD50 not determined for mixture.",
            "section_12_ecological_information": "Do not empty into drains. Low bioaccumulation.",
            "section_13_disposal_considerations": "Dispose of in accordance with regional environmental laws.",
            "section_14_transport_information": "UN1170, Ethanol Solution, Class 3, Packing Group II.",
            "section_15_regulatory_information": "TSCA Inventory compliant. US OSHA Hazard Communication.",
            "section_16_other_information": "Prepared by ChemShield AI. Revision Date: 2026-11-21.",
        }

    def test_sds_structural_completeness_all_16_sections(self) -> None:
        """Arrange: Valid 16-section dictionary. Act & Assert."""
        dim = SDSJudgeEvaluator.evaluate_sds_structural(self.mock_sds)
        self.assertEqual(dim.score, 10.0)
        self.assertIn("16 of 16", dim.reasoning)

    def test_sds_structural_completeness_missing_sections(self) -> None:
        """Arrange: Incomplete dictionary (missing 6 sections). Act & Assert."""
        incomplete_sds = dict(self.mock_sds)
        incomplete_sds["section_5_fire_fighting"] = ""
        incomplete_sds["section_6_accidental_release"] = ""
        incomplete_sds["section_7_handling_storage"] = ""
        incomplete_sds["section_8_exposure_controls"] = ""

        dim = SDSJudgeEvaluator.evaluate_sds_structural(incomplete_sds)
        self.assertLess(dim.score, 10.0)
        self.assertEqual(dim.score, 7.5)

    def test_regulatory_faithfulness_matching_pels(self) -> None:
        """Arrange: Chemical flags with Ethanol. Act & Assert."""
        flags = [{"chemical_name": "Ethanol", "regulatory_limit": "1000 ppm TWA"}]
        dim = SDSJudgeEvaluator.evaluate_regulatory_faithfulness(
            flags,
            self.mock_sds["section_8_exposure_controls"],
        )
        self.assertEqual(dim.score, 10.0)

    def test_regulatory_faithfulness_missing_chemical(self) -> None:
        """Arrange: Flags with Benzene not present in text. Act & Assert."""
        flags = [{"chemical_name": "Benzene", "regulatory_limit": "1.0 ppm TWA"}]
        dim = SDSJudgeEvaluator.evaluate_regulatory_faithfulness(
            flags,
            self.mock_sds["section_8_exposure_controls"],
        )
        self.assertEqual(dim.score, 0.0)

    def test_regional_nomenclature_us_jurisdiction(self) -> None:
        """Arrange: US region with OSHA and TSCA in text. Act & Assert."""
        dim = SDSJudgeEvaluator.evaluate_regional_nomenclature(self.mock_sds, "US")
        self.assertEqual(dim.score, 10.0)

    def test_safety_clarity_actionable_keywords(self) -> None:
        """Arrange: First aid and accidental release texts. Act & Assert."""
        dim = SDSJudgeEvaluator.evaluate_safety_clarity(self.mock_sds)
        self.assertGreaterEqual(dim.score, 8.0)

    def test_full_rubric_runs_and_computes_overall_score(self) -> None:
        """Arrange: Run full rubric. Act & Assert."""
        flags = [{"chemical_name": "Ethanol", "regulatory_limit": "1000 ppm TWA"}]
        result: JudgeEvaluationResult = SDSJudgeEvaluator.run_full_rubric(
            sds_dict=self.mock_sds,
            chemical_flags=flags,
            target_jurisdiction="US",
            minimum_gate_score=8.5,
        )
        self.assertTrue(result.passed_gate)
        self.assertGreaterEqual(result.overall_score, 8.5)
        self.assertEqual(len(result.dimensions), 4)

    def test_pairwise_counterbalanced_evaluation(self) -> None:
        """Arrange: Compare Candidate A (score 9.2) and Candidate B (score 7.5). Act & Assert."""
        comp: PairwiseComparisonResult = SDSJudgeEvaluator.evaluate_pairwise_counterbalanced(
            candidate_a_score=9.2,
            candidate_b_score=7.5,
            candidate_a_name="Candidate A",
            candidate_b_name="Candidate B",
        )
        self.assertEqual(comp.preferred_candidate, "Candidate A")
        self.assertFalse(comp.position_bias_detected)

    def test_check_regression_gate_passes_on_high_score(self) -> None:
        """Arrange: High score and critical pass. Act & Assert."""
        eval_result = JudgeEvaluationResult(
            overall_score=9.4,
            passed_gate=True,
            critique="Passed all standards.",
        )
        passed, failures = SDSJudgeEvaluator.check_regression_gate(
            eval_result=eval_result,
            critical_chemical_pass=True,
            minimum_score_threshold=8.5,
        )
        self.assertTrue(passed)
        self.assertEqual(len(failures), 0)

    def test_check_regression_gate_fails_on_critical_failure(self) -> None:
        """Arrange: Critical chemical failure. Act & Assert."""
        eval_result = JudgeEvaluationResult(
            overall_score=9.4,
            passed_gate=True,
            critique="Passed rubric but toxic check failed.",
        )
        passed, failures = SDSJudgeEvaluator.check_regression_gate(
            eval_result=eval_result,
            critical_chemical_pass=False,
            minimum_score_threshold=8.5,
        )
        self.assertFalse(passed)
        self.assertTrue(any("Safety-critical" in f for f in failures))


if __name__ == "__main__":
    unittest.main()
