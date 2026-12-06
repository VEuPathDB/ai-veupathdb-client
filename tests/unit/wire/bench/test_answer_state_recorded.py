import os
from pathlib import Path

import pytest

from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.bench.conform import conform
from veupathdb.testing.wire.bench.snapshot import Snapshot, write_snapshot

E2E_WIRE = Path(os.environ.get("E2E_WIRE", ""))
needs_recordings = pytest.mark.skipif(
    "E2E_WIRE" not in os.environ, reason="E2E_WIRE names no e2e recording directory"
)
HOSTS = ["qa.plasmodb.org", "qa.toxodb.org", "qa.vectorbase.org", "qa.fungidb.org"]


@needs_recordings
@pytest.mark.parametrize("host", HOSTS)
def test_every_recorded_exchange_a_judging_run_reaches_is_equal(
    tmp_path: Path, host: str
) -> None:
    store = WireStore(E2E_WIRE)
    write_snapshot([store], host, tmp_path / "snap", assume_build=72)
    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store, judging=True)

    assert [(t.family, t.first_difference) for t in report.families if t.differs] == []
    (state,) = [tally for tally in report.families if tally.family == "state"]
    assert state.handlers["POST /users/{u}/strategies"].equal > 0
    assert state.handlers["GET /users/{u}/strategies/{id}"].equal > 0
