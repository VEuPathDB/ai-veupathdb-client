from __future__ import annotations

from veupathdb.testing.wire.bench.answer.model import (
    Answered,
    AnswerRequest,
    CaseState,
    Miss,
)
from veupathdb.testing.wire.bench.snapshot import Snapshot


def answer(
    request: AnswerRequest, case: CaseState, snapshot: Snapshot
) -> Answered | Miss:
    return Miss(reason="the computed family answers nothing yet")
