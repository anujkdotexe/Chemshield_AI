"""Agent-to-agent and SDS scoring endpoints."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException

from src.a2a.protocol import A2AAgentCard, A2ARequest, A2AResponse
from src.a2a.server import A2AServer
from src.api.limits import enforce_usage_limit
from src.core.logger import logger
from src.core.models import SDSDocument
from src.evals.judge import JudgeEvaluationResult, SDSJudgeEvaluator
from src.evals.sds_adapter import sds_to_rubric_dict

router = APIRouter(prefix="/api/v1")
_a2a = A2AServer()
MAX_SHEET_CHARS = 100_000


@router.get("/a2a/card", response_model=A2AAgentCard)
async def agent_card() -> A2AAgentCard:
    return _a2a.get_agent_card()


@router.post("/a2a/tasks", response_model=A2AResponse, dependencies=[Depends(enforce_usage_limit)])
async def agent_task(request: A2ARequest) -> A2AResponse:
    if not request.user_input.strip():
        raise HTTPException(status_code=400, detail="Formulation input text cannot be empty.")
    try:
        return await _a2a.handle_request(request)
    except Exception as e:
        logger.error(f"a2a task failed: {e}")
        raise HTTPException(status_code=500, detail="The request could not be completed. Please try again.") from e


@router.post("/eval/judge", response_model=JudgeEvaluationResult, dependencies=[Depends(enforce_usage_limit)])
async def score_sds(sds: SDSDocument, region: Literal["US", "EU", "JP", "CA", "GB"] = "US") -> JudgeEvaluationResult:
    """Rule-based quality score for a Safety Data Sheet. Spends no model quota."""
    size = sum(len(s.title) + len(s.content) for s in sds.sections)
    if len(sds.sections) > 32 or size > MAX_SHEET_CHARS:
        raise HTTPException(status_code=400, detail="The data sheet is too large to score.")
    return SDSJudgeEvaluator.run_full_rubric(sds_to_rubric_dict(sds), [], region)
