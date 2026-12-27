"""Weak solutions are not judged by the pure solute's boiling point."""

import asyncio
import unittest
from unittest.mock import patch

from src.agents import agentic
from src.agents.sds_author_agent import _build_thermal_warnings
from src.core.boiling import check_boiling
from src.core.constants import BOILING_POINTS_CELSIUS
from src.core.models import ExtractedChemical, ExtractedHardware
from src.core.state import AgentState


def mix(solute, amount, water=True):
    chems = [ExtractedChemical(name=solute, concentration=amount)]
    return chems + ([ExtractedChemical(name="Water")] if water else [])


def outcome(solute, amount, temp, water=True):
    hazards, reviews = check_boiling(mix(solute, amount, water), temp, BOILING_POINTS_CELSIUS)
    return "reject" if hazards else "review" if reviews else "ok"


class TestCheckBoiling(unittest.TestCase):
    def test_cases(self):
        cases = [
            ("Formaldehyde", "0.05%", 20, True, "review"),
            ("Formaldehyde", "37%", 20, True, "review"),
            ("Formaldehyde", None, 20, True, "review"),
            ("Formaldehyde", "37%", 60, True, "reject"),
            ("Formaldehyde", "100%", 20, True, "reject"),
            ("Formaldehyde", "37%", 20, False, "reject"),
            ("Formaldehyde", "0.05%", 100, True, "reject"),
            ("Ammonia", "0.5%", 20, True, "review"),
            ("Ammonia", "10%", 40, True, "reject"),
            ("Acetone", "500 ppm", 60, True, "review"),
            ("Acetone", "6%", 60, True, "reject"),
            ("Acetone", "0.1-30%", 60, True, "reject"),
            ("Acetone", "2 M", 60, True, "reject"),
            ("Acetone", None, 60, True, "reject"),
            ("Acetone", "99%", 60, False, "reject"),
            ("Benzene", "0.05%", 90, True, "review"),
            ("Benzene", "0.05%", 120, True, "reject"),
            ("Benzene", "6%", 90, True, "reject"),
            ("Benzene", "0.05%", 50, True, "ok"),
        ]
        for solute, amount, temp, water, expected in cases:
            with self.subTest(solute=solute, amount=amount, temp=temp, water=water):
                self.assertEqual(outcome(solute, amount, temp, water), expected)


class TestOtherPlaces(unittest.TestCase):
    def test_what_if_does_not_verify_a_vapour_case(self):
        state = AgentState(user_input="", chemicals=mix("Acetone", "0.5%"))
        work = agentic._Investigation(state)
        reply = asyncio.run(work.what_if_equipment("borosilicate glass beaker", 60))
        self.assertIn("needs review", reply)
        self.assertNotIn("would boil", reply)
        self.assertEqual(work.verified, [])

    def test_data_sheet_warning(self):
        hardware = [ExtractedHardware(name="beaker", target_temperature_celsius=20)]
        self.assertIn("VAPOUR WARNING", _build_thermal_warnings(mix("Formaldehyde", "0.05%"), hardware))
        self.assertIn("HEAT WARNING", _build_thermal_warnings(mix("Formaldehyde", "100%"), hardware))


if __name__ == "__main__":
    unittest.main()
