from __future__ import annotations

from veupathdb.testing.wire.bench.answer.model import (
    Answered,
    AnswerRequest,
    CaseState,
    Miss,
)
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.bench.tree import Node
from veupathdb.testing.wire.models import Exchange


def answer(
    request: AnswerRequest, case: CaseState, snapshot: Snapshot
) -> Answered | Miss:
    return Miss(reason="the state family answers nothing yet")


def step_tree(step_id: int, case: CaseState, snapshot: Snapshot) -> Node | Miss:
    return Miss(reason="the state family holds no step tree yet")


def apply_seed(exchange: Exchange, case: CaseState, snapshot: Snapshot) -> Miss | None:
    return Miss(reason="the state family applies no seed yet")
