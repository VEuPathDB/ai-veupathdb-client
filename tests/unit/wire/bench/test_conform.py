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
from veupathdb.testing.wire.bench.conform import FamilyTally, conform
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


RECORDED: JSONObject = json.loads(
    (Path(__file__).parent / "state_recorded.json").read_text()
)
GO = "GenesByGoTerm"
GO_SENT = {
    "organism": '["Plasmodium falciparum 3D7"]',
    "go_term": "N/A",
    "go_term_evidence": '["Curated","Computed"]',
    "go_term_slim": "No",
    "go_typeahead": '["GO:0044217"]',
}
STEPS = f"{USER}/steps"
STRATEGIES = f"{USER}/strategies"


def _object(value: object) -> JSONObject:
    assert isinstance(value, dict)
    return value


def _state_wire(root: Path, read: JSONObject, ms: float = 12.0) -> WireStore:
    store = WireStore(root)
    wire = Recorder(store)
    definitions = _object(RECORDED["definitions"])
    wire.add("GET", f"{CATALOG}/{GO}", response={"searchData": definitions[GO]})
    counted = wire.add(
        "POST",
        f"{CATALOG}/{GO}/reports/standard",
        {
            "searchConfig": {"parameters": GO_SENT},
            "reportConfig": {"pagination": {"offset": 0, "numRecords": 0}},
        },
        {
            "records": [],
            "meta": {
                "totalCount": 3,
                "displayTotalCount": 3,
                "viewTotalCount": 3,
                "responseCount": 0,
            },
        },
    )
    wire.exchanges[-1] = counted.model_copy(update={"ms": ms})
    sent = {"searchName": GO, "searchConfig": {"parameters": GO_SENT}}
    wire.add("POST", STEPS, {**sent, "customName": "GO one"}, {"id": 227426360})
    leaf = _object(RECORDED["leaf_read"])
    parameters: JSONObject = dict(GO_SENT)
    config: JSONObject = {**_object(leaf["searchConfig"]), "parameters": parameters}
    step: JSONObject = {
        **leaf,
        "customName": "GO one",
        "baseCustomName": "GO one",
        "searchConfig": config,
    }
    wire.add("GET", f"{STEPS}/227426360", response={**step, **read})
    tree: JSONObject = {"stepId": 227426360}
    wire.add(
        "POST",
        STRATEGIES,
        {"name": "s", "isPublic": False, "isSaved": False, "stepTree": tree},
        {"id": 214698000},
    )
    validation: JSONObject = {"level": "SEMANTIC", "isValid": True}
    wire.add(
        "GET",
        f"{STRATEGIES}/214698000",
        response={
            **_object(RECORDED["strategy_read"]),
            "name": "s",
            "description": "",
            "rootStepId": 227426360,
            "strategyId": 214698000,
            "leafAndTransformStepCount": 1,
            "stepTree": tree,
            "steps": {
                "227426360": {
                    **step,
                    "estimatedSize": 3,
                    "strategyId": 214698000,
                    "validation": validation,
                }
            },
        },
    )
    wire.cassette()
    return store


def _state_report(tmp_path: Path, read: JSONObject, ms: float = 12.0) -> FamilyTally:
    _state_wire(tmp_path / "recorded", {}, ms)
    write_snapshot(
        [WireStore(tmp_path / "recorded")], PLASMO, tmp_path / "snap", assume_build=72
    )
    _state_wire(tmp_path / "planted", read)
    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "planted"))
    (state,) = [tally for tally in report.families if tally.family == "state"]
    return state


def test_a_state_read_equal_in_every_derived_value_is_equal(tmp_path: Path) -> None:
    state = _state_report(tmp_path, {})

    assert (state.sent, state.equal, state.differs, state.slow) == (4, 4, 0, 0)


def test_a_state_read_sized_over_a_slow_leaf_waits(tmp_path: Path) -> None:
    state = _state_report(tmp_path, {}, SLOW_MS)

    assert (state.equal, state.slow) == (4, 1)


@pytest.mark.parametrize(
    "read",
    [
        {"customName": "GO two"},
        {"estimatedSize": 3},
        {"searchName": "GenesByTaxon"},
        {"validation": {"level": "SEMANTIC", "isValid": True}},
        {"strategyId": 1},
    ],
)
def test_a_state_read_differing_in_a_derived_value_differs(
    tmp_path: Path, read: JSONObject
) -> None:
    state = _state_report(tmp_path, read)

    assert (state.equal, state.differs) == (3, 1)
    assert state.first_difference == f"t/one seq 3 GET {STEPS}/227426360: body"


@pytest.mark.parametrize(
    "read",
    [
        {"createdTime": "2020-01-01T00:00:00.000"},
        {"lastRunTime": "2020-01-01T00:00:00.000"},
    ],
)
def test_account_copied_fields_are_compared_on_shape_only(
    tmp_path: Path, read: JSONObject
) -> None:
    state = _state_report(tmp_path, read)

    assert (state.equal, state.differs) == (4, 0)


def test_a_recorded_id_is_compared_after_mapping(tmp_path: Path) -> None:
    state = _state_report(tmp_path, {"id": 227426360})

    assert (state.equal, state.differs) == (4, 0)
