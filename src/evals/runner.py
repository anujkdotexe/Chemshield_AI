"""
ChemShield AI: regression check over benchmark_dataset.jsonl.

Fails when fewer than 90% of verdicts match, or any benzene or formaldehyde case
is wrong.
"""

import json
import os
import tempfile
from typing import Any

from pydantic import BaseModel, Field

from src.agents.supervisor import run_supervisor
from src.core.logger import logger
from src.infrastructure import cache


class BenchmarkResultItem(BaseModel):
    """Result of a single benchmark test case."""
    index: int
    user_input: str
    expected_status: str
    actual_status: str
    passed: bool
    defect_category: str | None = None
    defect_explanation: str | None = None
    execution_time_ms: int = 0


class BenchmarkSummaryReport(BaseModel):
    """Aggregated regression and benchmark summary report."""
    total_cases: int
    passed_cases: int
    failed_cases: int
    accuracy_percentage: float
    critical_chemical_accuracy: float
    regression_gate_passed: bool
    results: list[BenchmarkResultItem] = Field(default_factory=list)
    failure_breakdown: dict[str, int] = Field(default_factory=dict)


def _load_dataset_records(dataset_path: str) -> list[dict[str, Any]]:
    """Synchronously load benchmark dataset records from jsonl file."""
    records = []
    with open(dataset_path, "r", encoding="utf-8") as f:
        for line in f:
            line_str = line.strip()
            if line_str:
                records.append(json.loads(line_str))
    return records


class BenchmarkRunner:
    """Automated benchmark test runner for CI/CD gates."""

    @classmethod
    async def run_benchmark(
        cls,
        dataset_path: str = "benchmark_dataset.jsonl",
    ) -> BenchmarkSummaryReport:
        """Run benchmark evaluation suite."""
        if not os.path.isabs(dataset_path):
            dataset_path = os.path.abspath(dataset_path)

        if not os.path.exists(dataset_path):
            raise FileNotFoundError(f"Benchmark dataset not found at {dataset_path}")

        records = _load_dataset_records(dataset_path)

        results: list[BenchmarkResultItem] = []
        passed_count = 0
        critical_passed = 0
        critical_total = 0
        failure_breakdown: dict[str, int] = {
            "retrieval_defect": 0,
            "extraction_defect": 0,
            "reasoning_defect": 0,
            "formatting_defect": 0,
        }

        for idx, item in enumerate(records, start=1):
            user_input = item["user_input"]
            expected = item["expected_status"]

            # Is this a critical toxic chemical test (e.g. Benzene)?
            is_critical = "benzene" in user_input.lower() or "formaldehyde" in user_input.lower()
            if is_critical:
                critical_total += 1

            result = await run_supervisor(user_input, intent="audit")
            report = result.compliance_report
            actual = report.overall_approval_status
            passed = (actual == expected)

            defect_cat = None
            defect_expl = None

            if passed:
                passed_count += 1
                if is_critical:
                    critical_passed += 1
            else:
                # Classify defect
                if len(report.chemical_flags) == 0:
                    defect_cat = "extraction_defect"
                    defect_expl = "Chemical entity was not extracted from user input."
                elif any(c.retrieval_source == "unknown" and c.chemical_name.lower() in ["benzene", "acetone"] for c in report.chemical_flags):
                    defect_cat = "retrieval_defect"
                    defect_expl = "Regulatory lookup failed for known chemical standard."
                elif actual != expected:
                    defect_cat = "reasoning_defect"
                    defect_expl = f"Calculated verdict '{actual}' does not match expected '{expected}'."
                else:
                    defect_cat = "formatting_defect"
                    defect_expl = "Report structure or output format error."

                failure_breakdown[defect_cat] = failure_breakdown.get(defect_cat, 0) + 1
                logger.warning(
                    f"[Benchmark Case {idx} FAILED] Expected: {expected}, Got: {actual} ({defect_cat})"
                )

            results.append(
                BenchmarkResultItem(
                    index=idx,
                    user_input=user_input,
                    expected_status=expected,
                    actual_status=actual,
                    passed=passed,
                    defect_category=defect_cat,
                    defect_explanation=defect_expl,
                    execution_time_ms=int(result.total_latency_seconds * 1000),
                )
            )

        total = len(records)
        accuracy = round((passed_count / total) * 100.0, 2) if total > 0 else 0.0
        critical_acc = round((critical_passed / critical_total) * 100.0, 2) if critical_total > 0 else 100.0
        gate_passed = (accuracy >= 90.0) and (critical_acc == 100.0)

        return BenchmarkSummaryReport(
            total_cases=total,
            passed_cases=passed_count,
            failed_cases=total - passed_count,
            accuracy_percentage=accuracy,
            critical_chemical_accuracy=critical_acc,
            regression_gate_passed=gate_passed,
            results=results,
            failure_breakdown=failure_breakdown,
        )


if __name__ == "__main__":
    # Regression gate: needs a model API key. Exits non-zero when the gate fails.
    import asyncio
    import sys

    # Saved answers would hide a regression, so start from an empty cache.
    cache.DB_PATH = os.path.join(tempfile.mkdtemp(), "benchmark.db")
    cache._init_db()

    summary = asyncio.run(BenchmarkRunner.run_benchmark())
    print(summary.model_dump_json(indent=2, exclude={"results"}))
    sys.exit(0 if summary.regression_gate_passed else 1)
