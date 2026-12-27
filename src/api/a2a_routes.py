"""Agent-to-agent and SDS scoring endpoints."""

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


@router.get("/a2a/card", response_model=A2AAgentCard)
async def agent_card() -> A2AAgentCard:
    return _a2a.get_agent_card()


@router.post("/a2a/tasks", response_model=A2AResponse, dependencies=[Depends(enforce_usage_limit)])
async def agent_task(request: A2ARequest) -> A2AResponse:
    try:
        return await _a2a.handle_request(request)
    except Exception as e:
        logger.error(f"a2a task failed: {e}")
        raise HTTPException(status_code=500, detail="The request could not be completed. Please try again.") from e


@router.post("/eval/judge", response_model=JudgeEvaluationResult)
async def score_sds(sds: SDSDocument, region: str = "US") -> JudgeEvaluationResult:
    """Rule-based quality score for a Safety Data Sheet. Spends no model quota."""
    return SDSJudgeEvaluator.run_full_rubric(sds_to_rubric_dict(sds), [], region)
