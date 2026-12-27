"""A2A interface and regression runner, with the model-backed pipeline mocked."""

import unittest
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from src.a2a.protocol import A2ARequest
from src.api import limits, server
from src.core.models import (
    AgentRunResult,
    ComplianceReport,
    PipelineMetrics,
    SDSDocument,
    SDSSection,
    TraceStep,
)
from src.evals import runner


def _result(status="REJECTED"):
    return AgentRunResult(
        compliance_report=ComplianceReport(
            chemical_flags=[], hardware_flags=[], overall_approval_status=status, summary="done",
            metrics=PipelineMetrics(rag_context_relevancy=1, agent_tool_call_success_rate=1,
                                    llm_instruction_following=1, total_latency=0),
        ),
        sds_document=SDSDocument(product_name="X", revision_date="today", sections=[
            SDSSection(section_number=n, title="t", content="enough content to count here") for n in range(1, 17)
        ]),
        trace=[TraceStep(agent="ChemicalAgent", action="lookup", observation="found", timestamp_ms=1)],
    )


class TestA2A(unittest.TestCase):
    def setUp(self):
        limits._recent.clear()
        limits._day.update(date="", count=0)
        self.client = TestClient(server.app)

    def test_card(self):
        self.assertEqual(self.client.get("/api/v1/a2a/card").json()["agent_id"], "chemshield-ai")

    def test_card_schema_matches_the_request(self):
        schema = self.client.get("/api/v1/a2a/card").json()["input_schema"]
        self.assertLessEqual(set(schema["properties"]), set(A2ARequest.model_fields))
        self.assertEqual(schema["required"], ["user_input"])

    def test_task(self):
        with patch("src.a2a.server.run_supervisor", AsyncMock(return_value=_result())):
            body = self.client.post("/api/v1/a2a/tasks", json={"user_input": "6% benzene"}).json()
        self.assertEqual(body["status"], "REJECTED")
        self.assertIn("COMPLIANCE AUDIT DOSSIER", body["artifacts"]["dossier"])
        self.assertEqual(len(body["artifacts"]["decision_ledger"]), 1)
        self.assertEqual(body["artifacts"]["sds_quality"]["dimensions"][0]["score"], 10.0)
        self.assertEqual(body["lifecycle_events"][-1]["event_type"], "evaluation_completed")

    def test_task_rejects_bad_input(self):
        for payload in ({"user_input": "x" * 2001}, {"user_input": "a", "intent": "nope"}):
            self.assertEqual(self.client.post("/api/v1/a2a/tasks", json=payload).status_code, 422)

    def test_new_posts_share_the_usage_limit(self):
        sheet = _result().sds_document.model_dump()
        codes = [self.client.post("/api/v1/eval/judge", json=sheet).status_code for _ in range(limits.PER_MINUTE)]
        self.assertEqual(set(codes), {200})
        self.assertEqual(self.client.post("/api/v1/eval/judge", json=sheet).status_code, 429)
        self.assertEqual(self.client.post("/api/v1/a2a/tasks", json={"user_input": "a"}).status_code, 429)

    def test_blank_and_oversized_input_is_refused(self):
        self.assertEqual(self.client.post("/api/v1/a2a/tasks", json={"user_input": "   "}).status_code, 400)
        sheet = _result().sds_document.model_dump()
        sheet["sections"][0]["content"] = "x" * 100_001
        self.assertEqual(self.client.post("/api/v1/eval/judge", json=sheet).status_code, 400)
        self.assertEqual(self.client.post("/api/v1/eval/judge?region=ZZ", json=sheet).status_code, 422)

    def test_task_errors_do_not_leak(self):
        with patch("src.a2a.server.run_supervisor", AsyncMock(side_effect=RuntimeError("secret detail"))):
            res = self.client.post("/api/v1/a2a/tasks", json={"user_input": "water"})
        self.assertEqual(res.status_code, 500)
        self.assertNotIn("secret", res.text)

    def test_score_endpoint(self):
        res = self.client.post("/api/v1/eval/judge", json=_result().sds_document.model_dump())
        self.assertEqual(res.status_code, 200)


class TestRegressionRunner(unittest.IsolatedAsyncioTestCase):
    async def test_gate_fails_when_verdicts_are_wrong(self):
        with patch.object(runner, "run_supervisor", AsyncMock(return_value=_result("APPROVED"))):
            summary = await runner.BenchmarkRunner.run_benchmark()
        self.assertFalse(summary.regression_gate_passed)
        self.assertGreater(summary.total_cases, 0)


if __name__ == "__main__":
    unittest.main()
