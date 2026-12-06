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
    exchange = snapshot.keyed.answer(request.key())
    if exchange is None:
        return Miss(reason="unrecorded key")
    return Answered(
        status=exchange.status,
        body=snapshot.keyed.body(exchange),
        content_type=exchange.content_type,
        set_cookies=tuple(exchange.set_cookies),
    )
