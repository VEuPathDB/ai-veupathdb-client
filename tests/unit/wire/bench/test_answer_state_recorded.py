import json
import os
from collections import Counter
from pathlib import Path

import pytest

from veupathdb.json_types import JSONValue
from veupathdb.testing.wire import FAKE_USER_ID, WireStore
from veupathdb.testing.wire.bench.answer import computed, state
from veupathdb.testing.wire.bench.answer.model import (
    Answered,
    AnswerRequest,
    CaseState,
    Miss,
    Sized,
)
from veupathdb.testing.wire.bench.inventory import class_of, shape_of
from veupathdb.testing.wire.bench.shapes import field_shape
from veupathdb.testing.wire.bench.snapshot import Snapshot, write_snapshot
from veupathdb.testing.wire.idmap import IdMap
from veupathdb.testing.wire.models import Cassette, Exchange

E2E_WIRE = Path(os.environ.get("E2E_WIRE", ""))
needs_recordings = pytest.mark.skipif(
    "E2E_WIRE" not in os.environ, reason="E2E_WIRE names no e2e recording directory"
)
HOSTS = ["qa.plasmodb.org", "qa.toxodb.org", "qa.vectorbase.org", "qa.fungidb.org"]
_LIST = "GET /users/{u}/strategies"


def _items(body: bytes) -> set[str]:
    listed: JSONValue = json.loads(body)
    assert isinstance(listed, list)
    return {json.dumps(field_shape(item), sort_keys=True) for item in listed}


def _same(kind: str, ours: bytes, theirs: bytes) -> bool:
    if kind == _LIST:
        return _items(ours) <= _items(theirs)
    return field_shape(json.loads(ours)) == field_shape(json.loads(theirs))


def _reported_step(exchange: Exchange, ids: IdMap) -> int | None:
    parts = ids.rewrite_path(exchange.path).split("/")
    if exchange.method != "POST" or "reports" not in parts or "steps" not in parts:
        return None
    held = parts[parts.index("steps") + 1]
    return int(held) if held.isdigit() else None


class _Replay:
    def __init__(self, store: WireStore, snapshot: Snapshot, host: str) -> None:
        self.store = store
        self.snapshot = snapshot
        self.host = host
        self.verdicts: Counter[tuple[str, str]] = Counter()
        self.differences: list[str] = []

    def cassette(self, cassette: Cassette) -> None:
        case, ids = CaseState(cassette.header.cassette), IdMap(FAKE_USER_ID)
        for exchange in cassette.exchanges:
            if exchange.host != self.host:
                continue
            reported = _reported_step(exchange, ids)
            if reported is not None:
                case.reported(reported)
            if class_of(exchange.method, exchange.path) != "state":
                continue
            if not self.one(exchange, case, ids):
                return

    def one(self, exchange: Exchange, case: CaseState, ids: IdMap) -> bool:
        shape = shape_of(exchange.method, exchange.path)
        kind = f"{shape.method} {shape.template}"
        request = AnswerRequest(
            host=self.host,
            method=exchange.method,
            path=ids.rewrite_path(exchange.path),
            query=tuple(exchange.query),
            body=ids.rewrite_body(exchange.request_bytes().decode()).encode(),
        )
        answered = state.answer(request, case, self.snapshot)
        if isinstance(answered, Miss):
            self.verdicts[kind, "miss"] += 1
            return False
        theirs = (
            b""
            if exchange.response is None
            else self.store.read_body(exchange.response)
        )
        ids.learn(exchange, theirs, answered.body)
        self.verdicts[kind, self.judged(kind, exchange, answered, theirs)] += 1
        return True

    def judged(
        self, kind: str, exchange: Exchange, answered: Answered, theirs: bytes
    ) -> str:
        reads = exchange.method == "GET" and exchange.status == 200
        if answered.status == exchange.status and (
            not reads or _same(kind, answered.body, theirs)
        ):
            return "equal"
        self.differences.append(f"{kind} seq {exchange.seq}")
        return "differs"


@needs_recordings
@pytest.mark.parametrize("host", HOSTS)
def test_every_recorded_wdk_state_exchange_answers_in_the_recordedfield_shape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    def one(step_id: int, case: CaseState, snapshot: Snapshot) -> Sized:
        return Sized(size=1, latency_ms=0.0)

    monkeypatch.setattr(computed, "estimated_size", one)
    store = WireStore(E2E_WIRE)
    write_snapshot([store], host, tmp_path / "snap", assume_build=72)
    with Snapshot(tmp_path / "snap") as snapshot:
        replay = _Replay(store, snapshot, host)
        for cassette in store.cassettes():
            replay.cassette(cassette)

    assert replay.differences == []
    assert replay.verdicts["POST /users/{u}/strategies", "equal"] > 0
    assert replay.verdicts["GET /users/{u}/strategies/{id}", "equal"] > 0
