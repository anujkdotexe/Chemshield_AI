"""Turns a 16-section SDSDocument into the dictionary the scoring rubric reads."""

from src.core.models import SDSDocument
from src.evals.judge import SDSJudgeEvaluator


def sds_to_rubric_dict(sds: SDSDocument) -> dict[str, str]:
    """Map section numbers 1-16 to the rubric's section keys."""
    keys = SDSJudgeEvaluator.MANDATORY_SECTIONS
    by_number = {s.section_number: s.content for s in sds.sections}
    return {key: by_number.get(number, "") for number, key in enumerate(keys, start=1)}
