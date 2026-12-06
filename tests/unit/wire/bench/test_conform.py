import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.unit.wire._flows import answer, flow
from tests.unit.wire.bench._wire import (
    PLASMO,
    SERVICE,
    SIGNALP,
    SIGNALP_VALUES,
    USER,
    Recorder,
)

from veupathdb.json_types import JSONObject
from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.__main__ import main
from veupathdb.testing.wire.bench.answer.addon import AnswerAddon
from veupathdb.testing.wire.bench.conform import conform
from veupathdb.testing.wire.bench.snapshot import Snapshot, write_snapshot
from veupathdb.testing.wire.signing import CASE_CLAIM

CATALOG = f"{SERVICE}/record-types/transcript/searches"
REPORT = f"{CATALOG}/{SIGNALP}/reports/standard"
GENES = [("PF3D7_0100100", "PF3D7_0100100.1"), ("PF3D7_0200100", "PF3D7_0200100.1")]
SLOW_MS = 12_000.0


def _body(records: list[tuple[str, str]]) -> JSONObject:
    return {
        "records": [
            {
                "tables": {},
                "displayName": gene,
                "recordClassName": "TranscriptRecordClasses.TranscriptRecordClass",
                "attributes": {"primary_key": gene},
                "id": [
                    {"name": "gene_source_id", "value": gene},
                    {"name": "source_id", "value": transcript},
                    {"name": "project_id", "value": "PlasmoDB"},
                ],
                "tableErrors": [],
            }
            for gene, transcript in records
        ],
        "meta": {
            "displayViewTotalCount": len(records),
            "tables": [],
            "pagination": {"offset": 0, "numRecords": 10},
            "cachePreviouslyExisted": False,
            "viewTotalCount": len(records),
            "sorting": [],
            "recordClassName": "transcript",
            "responseCount": len(records),
            "attributes": ["primary_key"],
            "totalCount": len(records),
            "displayTotalCount": len(records),
        },
    }


def _wire(
    root: Path, records: list[tuple[str, str]], ms: float = 40.0, *extra: str
) -> WireStore:
    store = WireStore(root)
    wire = Recorder(store)
    for path in extra:
        wire.add("GET", path, response=[])
    sent = {
        "searchConfig": {"parameters": SIGNALP_VALUES},
        "reportConfig": {
            "attributes": ["primary_key"],
            "pagination": {"offset": 0, "numRecords": 10},
        },
    }
    reported = wire.add("POST", REPORT, sent, _body(records))
    wire.exchanges[-1] = reported.model_copy(update={"ms": ms})
    wire.add("GET", CATALOG, response=[{"urlSegment": SIGNALP}])
    wire.cassette()
    return store


def _snapshot(tmp_path: Path, ms: float = 40.0) -> Path:
    _wire(tmp_path / "recorded", GENES, ms)
    write_snapshot(
        [WireStore(tmp_path / "recorded")], PLASMO, tmp_path / "snap", assume_build=72
    )
    return tmp_path / "snap"


def test_a_conformant_wire_is_equal_in_every_family(tmp_path: Path) -> None:
    with Snapshot(_snapshot(tmp_path)) as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "recorded"))

    assert [
        (tally.family, tally.sent, tally.equal, tally.differs, tally.miss)
        for tally in report.families
    ] == [("computed", 1, 1, 0, 0), ("keyed", 1, 1, 0, 0)]
    assert not report.differs()


def test_a_planted_difference_is_reported_and_exits_nonzero(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path)
    _wire(tmp_path / "planted", list(reversed(GENES)))

    with Snapshot(snap) as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "planted"))

    computed = report.families[0]
    assert (computed.family, computed.equal, computed.differs) == ("computed", 0, 1)
    assert computed.first_difference is not None
    assert computed.first_difference.startswith("t/one seq 0 POST ")
    assert report.differs()
    with pytest.raises(SystemExit) as stopped:
        main(["conform", "--snapshot", str(snap), "--wire", str(tmp_path / "planted")])
    assert stopped.value.code == 1


def test_cache_previously_existed_is_never_compared(tmp_path: Path) -> None:
    with Snapshot(_snapshot(tmp_path)) as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "recorded"))

    assert report.families[0].equal == 1


def test_a_miss_halts_the_rest_of_its_cassette(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path)
    _wire(tmp_path / "missing", GENES, 40.0, f"{USER}/baskets")

    with Snapshot(snap) as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "missing"))

    assert [
        (tally.family, tally.sent, tally.miss, tally.halted, tally.first_miss)
        for tally in report.families
    ] == [
        ("computed", 1, 0, 1, None),
        ("keyed", 1, 0, 1, None),
        ("none", 1, 1, 0, f"t/one seq 0 GET {USER}/baskets: unknown shape"),
    ]
    assert not report.differs()


def test_conform_counts_answers_that_would_wait(tmp_path: Path) -> None:
    with Snapshot(_snapshot(tmp_path, SLOW_MS)) as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "recorded"))

    assert [(tally.family, tally.slow) for tally in report.families] == [
        ("computed", 1),
        ("keyed", 0),
    ]


def test_the_conform_command_prints_each_family(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snap = _snapshot(tmp_path)

    main(["conform", "--snapshot", str(snap), "--wire", str(tmp_path / "recorded")])

    printed = capsys.readouterr().out.splitlines()
    assert (
        "computed: sent 1, equal 1, superseded 0, differs 0, miss 0, halted 0, slow 0"
        in printed
    )
    assert (
        "keyed: sent 1, equal 1, superseded 0, differs 0, miss 0, halted 0, slow 0"
        in printed
    )


class FakeClock:
    def __init__(self) -> None:
        self.slept: list[float] = []

    def now(self) -> datetime:
        return datetime(2026, 12, 6, tzinfo=UTC)

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


async def _served(addon: AnswerAddon, path: str, body: object = None) -> int:
    begun = flow("POST", "http://localhost:8080/__bench/begin", b'{"case": "c"}')
    addon.request(begun)
    claims: JSONObject = {"sub": "b", "is_guest": False, "exp": 4102444800}
    claims[CASE_CLAIM] = "c"
    token = {"cookie": f"Authorization={addon.key.sign(claims)}"}
    content = b"" if body is None else json.dumps(body).encode()
    method = "GET" if body is None else "POST"
    made = flow(method, f"https://{PLASMO}{path}", content, token)
    addon.request(made)
    await addon.response(made)
    return answer(made).status_code


SENT = {
    "searchConfig": {"parameters": SIGNALP_VALUES},
    "reportConfig": {"pagination": {"offset": 0, "numRecords": 0}},
}


@pytest.mark.parametrize(
    ("ms", "threshold", "slept"),
    [(SLOW_MS, 10.0, [10.5]), (9_999.0, 10.0, []), (6_000.0, 5.0, [5.5])],
)
async def test_an_answer_waits_only_for_a_slow_leaf(
    tmp_path: Path, ms: float, threshold: float, slept: list[float]
) -> None:
    clock = FakeClock()
    with Snapshot(_snapshot(tmp_path, ms)) as snapshot:
        addon = AnswerAddon(
            snapshot, frozenset({PLASMO}), slow_count_seconds=threshold, clock=clock
        )
        status = await _served(addon, REPORT, SENT)

    assert (status, clock.slept) == (200, slept)


async def test_a_keyed_answer_never_waits(tmp_path: Path) -> None:
    clock = FakeClock()
    with Snapshot(_snapshot(tmp_path, SLOW_MS)) as snapshot:
        addon = AnswerAddon(snapshot, frozenset({PLASMO}), clock=clock)
        status = await _served(addon, CATALOG)

    assert (status, clock.slept) == (200, [])


def test_a_superseded_keyed_answer_is_judged_by_the_kept_one(tmp_path: Path) -> None:
    store = WireStore(tmp_path / "recorded")
    for name, answered in (("t/old", "old"), ("t/new", "new")):
        wire = Recorder(store)
        wire.add("GET", CATALOG, response=[{"urlSegment": answered}])
        wire.cassette(name)
    later = store.read_cassette("t/new")
    assert later is not None
    store.write_cassette(
        later.model_copy(
            update={
                "header": later.header.model_copy(
                    update={"recorded_at": datetime(2026, 12, 2, tzinfo=UTC)}
                )
            }
        )
    )
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store)

    keyed = report.families[0]
    assert (keyed.sent, keyed.equal, keyed.superseded, keyed.differs) == (2, 1, 1, 0)
    assert "keyed: sent 2, equal 1, superseded 1, differs 0" in keyed.line()
