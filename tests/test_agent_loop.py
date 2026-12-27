"""The agent loop, driven by a scripted model in place of a real one."""

import asyncio
import json
import unittest
from unittest.mock import patch

from src.agents import agentic, supervisor
from src.core.models import ExtractedChemical, ExtractedHardware
from src.core.state import AgentState


def _script(*steps):
    replies = [s if isinstance(s, str) else json.dumps({"thought": "t", "tool": s[0], "args": s[1]}) for s in steps]
    seen = []

    async def llm(messages, json_mode=False):
        seen.append(list(messages))
        return replies.pop(0)

    return llm, seen


def _state():
    return AgentState(
        user_input="6% benzene at 120C in a soda-lime glass beaker",
        chemicals=[ExtractedChemical(name="Benzene", concentration="6%")],
        hardware=[ExtractedHardware(name="soda-lime glass beaker", target_temperature_celsius=120)],
    )


class TestAgentLoop(unittest.TestCase):
    def run_loop(self, *steps):
        llm, seen = _script(*steps)
        state = _state()
        with patch.object(agentic, "llm_chat", llm):
            outcome = asyncio.run(agentic.run_agent_loop(state))
        return state, outcome, seen

    def test_observes_then_tests_a_fix(self):
        state, outcome, seen = self.run_loop(
            ("audit_equipment", {"name": "soda-lime glass beaker"}),
            ("what_if_equipment", {"name": "borosilicate glass beaker", "temperature_c": 120}),
            ("what_if_equipment", {"name": "borosilicate glass beaker", "temperature_c": 60}),
            ("finish", {"recommendations": ["Use borosilicate glass"], "concerns": [], "needs_review": False}),
        )
        self.assertIn("UNSAFE", seen[1][-1]["content"])
        self.assertEqual([f.status for f in state.hardware_flags], ["UNSAFE"])
        self.assertIn("would boil", seen[2][-1]["content"])
        self.assertEqual(len(outcome["verified_alternatives"]), 1)
        self.assertIn("60", outcome["verified_alternatives"][0])
        self.assertEqual(outcome["recommendations"], ["Use borosilicate glass"])

    def test_what_if_and_made_up_inputs_cannot_change_audits(self):
        state, _, _ = self.run_loop(
            ("what_if_chemical", {"name": "Benzene", "concentration": "0.5 ppm"}),
            ("audit_chemical", {"name": "Benzene", "concentration": "0.0%"}),
            ("finish", {}),
        )
        self.assertEqual(state.chemical_flags, [])
        self.assertEqual(state.chemicals[0].concentration, "6%")

    def test_bad_replies_are_recovered(self):
        state, outcome, seen = self.run_loop("not json", ("delete_everything", {}), ("finish", {"needs_review": True}))
        self.assertIn("failed", seen[1][-1]["content"])
        self.assertTrue(outcome["needs_review"])

    def test_line_breaks_inside_reply_and_last_step_notice(self):
        with patch.object(agentic, "MAX_STEPS", 1):
            _, outcome, seen = self.run_loop('{"tool": "finish", "args": {"recommendations": ["two\nlines"]}}')
        self.assertEqual(outcome["recommendations"], ["two\nlines"])
        self.assertIn("last step", seen[0][-1]["content"])

    def test_step_limit(self):
        with patch.object(agentic, "MAX_STEPS", 2):
            state, outcome, seen = self.run_loop(*[("request_sds", {})] * 3)
        self.assertEqual(len(seen), 2)
        self.assertTrue(outcome["wants_sds"])


class TestVerdictBoundary(unittest.TestCase):
    """Run the whole supervisor with an agent that skips every audit."""

    def test_agent_cannot_skip_checks(self):
        async def extract(text):
            state = _state()
            return state.chemicals, state.hardware, True

        llm, _ = _script(("finish", {"recommendations": ["looks fine"]}))

        async def summary(messages, json_mode=False):
            return "Summary sentence."

        with patch.object(supervisor, "_extract_entities", extract), \
             patch.object(supervisor, "llm_chat", summary), \
             patch.object(agentic, "llm_chat", llm), \
             patch.object(supervisor, "get_semantic_cache", return_value=None), \
             patch.object(supervisor, "set_semantic_cache"):
            report = asyncio.run(supervisor.run_supervisor("skip-check formulation")).compliance_report
        self.assertEqual(report.overall_approval_status, "REJECTED")
        self.assertEqual(report.agent_recommendations, ["looks fine"])
        self.assertEqual(len(report.hardware_flags), 1)


if __name__ == "__main__":
    unittest.main()
