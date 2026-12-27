"""
ChemShield AI - Agent-to-Agent (A2A) dispatcher.

Lets another agent discover this service and request an audit. It runs the same
supervisor pipeline as the web app and returns the result with a decision ledger
and a size-bounded summary (dossier) the calling agent can put in its context.
"""

from src.a2a.protocol import (
    A2AAgentCard,
    A2AEventType,
    A2AMessageEnvelope,
    A2ARequest,
    A2AResponse,
)
from src.agents.supervisor import run_supervisor
from src.context.engine import ContextCompactor, DecisionLedger
from src.core.logger import logger
from src.core.models import AgentRunResult, Intent
from src.evals.judge import SDSJudgeEvaluator
from src.evals.sds_adapter import sds_to_rubric_dict


class A2AServer:
    """A2A protocol dispatcher."""

    def __init__(self) -> None:
        self.card = A2AAgentCard()

    def get_agent_card(self) -> A2AAgentCard:
        """Return the capability card for this agent."""
        return self.card

    async def handle_request(self, request: A2ARequest) -> A2AResponse:
        """Run an audit or SDS request and package it for another agent."""
        logger.info("[A2A] Processing a task")
        events: list[A2AMessageEnvelope] = []

        def emit(event_type: A2AEventType, sender: str, recipient: str, payload: dict) -> None:
            events.append(A2AMessageEnvelope(
                conversation_id=request.conversation_id, sender_role=sender,
                recipient_role=recipient, event_type=event_type, payload=payload,
            ))

        emit(A2AEventType.SESSION_INITIALIZED, "supervisor", "system", {"intent": request.intent})
        result: AgentRunResult = await run_supervisor(
            request.user_input.strip(), intent=Intent(request.intent),
            region=request.region, language=request.language,
        )
        report = result.compliance_report
        status = report.overall_approval_status

        ledger = DecisionLedger()
        for step in result.trace:
            ledger.record_decision(
                agent=step.agent, action=step.action, rationale=step.observation,
                guardrail_override=step.action_source == "guardrail_override",
            )
            emit(A2AEventType.TOOL_CALL_EXECUTED, step.agent, "supervisor",
                 {"action": step.action, "status": step.status})

        dossier = ContextCompactor.compact(
            user_input=request.user_input, chemicals=report.chemical_flags,
            hardware=report.hardware_flags, ghs_profiles={},
            overall_status=status, decisions=ledger.get_entries(),
        )
        emit(A2AEventType.VERDICT_REACHED, "supervisor", "client", {"status": status})

        artifacts = {
            "chemicals_evaluated": [c.model_dump() for c in report.chemical_flags],
            "hardware_evaluated": [h.model_dump() for h in report.hardware_flags],
            "boundary_warnings": report.boundary_warnings,
            "metrics": report.metrics.model_dump(),
            "decision_ledger": ledger.get_summary_trace(),
            "dossier": ContextCompactor.format_dossier_for_author(dossier),
        }
        if result.sds_document:
            artifacts["sds_document"] = result.sds_document.model_dump()
        # The score counts English words, so it is only given for English sheets.
        if result.sds_document and request.language == "en":
            score = SDSJudgeEvaluator.run_full_rubric(
                sds_to_rubric_dict(result.sds_document),
                artifacts["chemicals_evaluated"], request.region,
            )
            artifacts["sds_quality"] = score.model_dump()
            emit(A2AEventType.EVALUATION_COMPLETED, "evaluator_judge", "supervisor",
                 {"score": score.overall_score})

        return A2AResponse(
            conversation_id=request.conversation_id, status=status, verdict=status,
            summary=report.summary, artifacts=artifacts, lifecycle_events=events,
        )
