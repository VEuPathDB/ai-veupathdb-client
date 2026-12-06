import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError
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
from veupathdb.testing.wire.bench.answer.addon import AnswerAddon, JudgingAddon
from veupathdb.testing.wire.bench.conform import (
    ConformReport,
    FamilyTally,
    HandlerTally,
    conform,
)
from veupathdb.testing.wire.bench.races import Race
from veupathdb.testing.wire.bench.snapshot import (
    Snapshot,
    SnapshotManifest,
    write_snapshot,
)
from veupathdb.testing.wire.serve import served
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
        "computed: sent 1, equal 1, superseded 0, differs 0, miss 0, halted 0,"
        " slow 0, other build 0, unfed 0, exempt 0" in printed
    )
    assert (
        "keyed: sent 1, equal 1, superseded 0, differs 0, miss 0, halted 0,"
        " slow 0, other build 0, unfed 0, exempt 0" in printed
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


def _two_answers(
    tmp_path: Path,
    path: str,
    old: bytes,
    new: bytes,
    old_builds: dict[str, int] | None = None,
) -> FamilyTally:
    store = WireStore(tmp_path / "recorded")
    for name, answered, builds, day in (
        ("t/new", new, {}, 2),
        ("t/old", old, old_builds or {}, 1),
    ):
        wire = Recorder(store)
        wire.add_raw("GET", path, None, answered)
        made = wire.cassette(name)
        store.write_cassette(
            made.model_copy(
                update={
                    "header": made.header.model_copy(
                        update={
                            "recorded_at": datetime(2026, 12, day, tzinfo=UTC),
                            "builds": builds,
                        }
                    )
                }
            )
        )
        if name == "t/new" and old_builds is not None:
            write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)
    if old_builds is None:
        write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)
    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store)
    (keyed,) = report.families
    return keyed


def test_a_superseded_answer_differing_in_dependent_order_is_equal(
    tmp_path: Path,
) -> None:
    def defined(order: list[str]) -> bytes:
        parameter = {"name": "p", "type": "string", "dependentParams": order}
        held = {"searchData": {"urlSegment": SIGNALP, "parameters": [parameter]}}
        return json.dumps(held).encode()

    keyed = _two_answers(
        tmp_path, f"{CATALOG}/{SIGNALP}", defined(["a", "b"]), defined(["b", "a"])
    )

    assert (keyed.superseded, keyed.equal, keyed.differs) == (1, 2, 0)


def _page(bundle: str) -> bytes:
    return f'<script src="/plasmo.qa/bundles/site-client.bundle-{bundle}.js">'.encode()


def test_an_answer_from_an_earlier_deploy_goes_to_the_snapshots_deploy(
    tmp_path: Path,
) -> None:
    keyed = _two_answers(tmp_path, "/plasmo.qa/app", _page("a1"), _page("b2"))

    assert (keyed.other_build, keyed.equal, keyed.differs) == (1, 1, 0)


def test_an_app_page_on_the_same_deploy_that_differs_is_a_difference(
    tmp_path: Path,
) -> None:
    keyed = _two_answers(tmp_path, "/plasmo.qa/app", _page("b2") + b"<p>", _page("b2"))

    assert (keyed.superseded, keyed.equal, keyed.differs) == (1, 1, 1)


def test_an_answer_on_another_build_goes_to_the_snapshots_build(
    tmp_path: Path,
) -> None:
    keyed = _two_answers(tmp_path, CATALOG, b"[1]", b"[2]", {PLASMO: 71})

    assert (keyed.other_build, keyed.equal, keyed.differs) == (1, 1, 0)


def test_a_superseded_keyed_answer_that_differs_is_a_difference(
    tmp_path: Path,
) -> None:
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
    assert (keyed.sent, keyed.equal, keyed.superseded, keyed.differs) == (2, 1, 1, 1)
    assert keyed.first_difference == f"t/old seq 0 GET {CATALOG}: body"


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


def test_a_judging_run_judges_the_exchanges_after_a_miss(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path)
    _wire(tmp_path / "missing", GENES, 40.0, f"{USER}/baskets")

    with Snapshot(snap) as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "missing"), judging=True)

    assert [
        (tally.family, tally.sent, tally.equal, tally.miss, tally.halted)
        for tally in report.families
    ] == [("computed", 1, 1, 0, 1), ("keyed", 1, 1, 0, 1), ("none", 1, 0, 1, 0)]


def test_state_is_reported_per_handler_with_the_unjudged_named(
    tmp_path: Path,
) -> None:
    _state_wire(tmp_path / "recorded", {})
    write_snapshot(
        [WireStore(tmp_path / "recorded")], PLASMO, tmp_path / "snap", assume_build=72
    )

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "recorded"), judging=True)

    (state,) = [tally for tally in report.families if tally.family == "state"]
    assert {
        name: (one.sent, one.judged(), one.equal, one.differs)
        for name, one in state.handlers.items()
    } == {
        "POST /users/{u}/steps": (1, 1, 1, 0),
        "GET /users/{u}/steps/{id}": (1, 1, 1, 0),
        "POST /users/{u}/strategies": (1, 1, 1, 0),
        "GET /users/{u}/strategies/{id}": (1, 1, 1, 0),
    }
    assert "PATCH /users/{u}/strategies/{id}" in report.unjudged
    assert "GET /users/{u}/steps/{id}" not in report.unjudged
    assert (
        "  GET /users/{u}/steps/{id}: sent 1, judged 1, equal 1, differs 0"
        in report.lines()
    )


def _listed(root: Path, listed: list[int]) -> WireStore:
    store = _state_wire(root, {})
    cassette = store.read_cassette("t/one")
    assert cassette is not None
    item: JSONObject = {
        **_object(RECORDED["list_item"]),
        "name": "s",
        "description": "",
        "rootStepId": 227426360,
        "leafAndTransformStepCount": 1,
        "nameOfFirstStep": "GO Term",
        "estimatedSize": 3,
    }
    items: list[JSONObject] = [{**item, "strategyId": one} for one in listed]
    wire = Recorder(store)
    wire.exchanges = list(cassette.exchanges)
    wire.add("GET", STRATEGIES, response=items)
    wire.cassette()
    return store


@pytest.mark.parametrize(
    ("listed", "differs"),
    [
        ([214698000], 0),
        ([], 1),
        ([999, 214698000], 0),
    ],
)
def test_the_strategy_list_is_compared_on_the_created_strategies(
    tmp_path: Path, listed: list[int], differs: int
) -> None:
    _listed(tmp_path / "recorded", [214698000])
    write_snapshot(
        [WireStore(tmp_path / "recorded")], PLASMO, tmp_path / "snap", assume_build=72
    )
    store = _listed(tmp_path / "listed", listed)

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store, judging=True)

    (state,) = [tally for tally in report.families if tally.family == "state"]
    judged = state.handlers["GET /users/{u}/strategies"]
    assert (judged.equal, judged.differs) == (1 - differs, differs)


def _two(root: Path, order: list[int]) -> WireStore:
    store = _listed(root, [])
    cassette = store.read_cassette("t/one")
    assert cassette is not None
    wire = Recorder(store)
    wire.exchanges = list(cassette.exchanges[:-1])
    sent = {"searchName": GO, "searchConfig": {"parameters": GO_SENT}}
    wire.add("POST", STEPS, {**sent, "customName": "GO two"}, {"id": 227426361})
    wire.add(
        "POST",
        STRATEGIES,
        {
            "name": "t",
            "isPublic": False,
            "isSaved": False,
            "stepTree": {"stepId": 227426361},
        },
        {"id": 214698001},
    )
    item: JSONObject = {
        **_object(RECORDED["list_item"]),
        "description": "",
        "leafAndTransformStepCount": 1,
        "nameOfFirstStep": "GO Term",
    }
    named: dict[int, JSONObject] = {
        214698000: {"name": "s", "rootStepId": 227426360, "estimatedSize": 3},
        214698001: {"name": "t", "rootStepId": 227426361},
    }
    wire.add(
        "GET",
        STRATEGIES,
        response=[{**item, **named[one], "strategyId": one} for one in order],
    )
    wire.cassette()
    return store


def test_the_strategy_list_is_compared_in_order(tmp_path: Path) -> None:
    write_snapshot(
        [_two(tmp_path / "recorded", [214698001, 214698000])],
        PLASMO,
        tmp_path / "snap",
        assume_build=72,
    )
    differs = []
    for order in ([214698001, 214698000], [214698000, 214698001]):
        store = _two(tmp_path / f"listed-{order[0]}", order)
        with Snapshot(tmp_path / "snap") as snapshot:
            report = conform(snapshot, store, judging=True)
        (state,) = [tally for tally in report.families if tally.family == "state"]
        differs.append(state.handlers["GET /users/{u}/strategies"].differs)

    assert differs == [0, 1]


def test_the_conform_command_judges_on_request(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    snap = _snapshot(tmp_path)

    main(
        [
            "conform",
            "--snapshot",
            str(snap),
            "--wire",
            str(tmp_path / "recorded"),
            "--judging",
        ]
    )

    assert capsys.readouterr().out.splitlines()[0].endswith(", judging")


def test_a_judging_run_feeds_a_missed_step_report_to_the_case(
    tmp_path: Path,
) -> None:
    def reported(root: Path) -> WireStore:
        store = _state_wire(root, {})
        cassette = store.read_cassette("t/one")
        assert cassette is not None
        wire = Recorder(store)
        wire.exchanges = list(cassette.exchanges)
        wire.add(
            "POST",
            f"{STEPS}/227426360/reports/standard",
            {
                "reportConfig": {
                    "pagination": {"offset": 0, "numRecords": 0},
                    "sorting": [{"attributeName": "gene_name", "direction": "ASC"}],
                }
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
        leaf = _object(RECORDED["leaf_read"])
        config: JSONObject = {
            **_object(leaf["searchConfig"]),
            "parameters": dict(GO_SENT),
        }
        wire.add(
            "GET",
            f"{STEPS}/227426360",
            response={
                **leaf,
                "customName": "GO one",
                "baseCustomName": "GO one",
                "searchConfig": config,
                "strategyId": 214698000,
            },
        )
        wire.cassette()
        return store

    reported(tmp_path / "recorded")
    write_snapshot(
        [WireStore(tmp_path / "recorded")], PLASMO, tmp_path / "snap", assume_build=72
    )
    store = reported(tmp_path / "planted")

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store, judging=True)

    (state,) = [tally for tally in report.families if tally.family == "state"]
    read = state.handlers["GET /users/{u}/steps/{id}"]
    assert (read.equal, read.differs) == (2, 0)


def test_an_exchange_naming_a_missed_create_is_not_judged(tmp_path: Path) -> None:
    _state_wire(tmp_path / "recorded", {})
    write_snapshot(
        [WireStore(tmp_path / "recorded")], PLASMO, tmp_path / "snap", assume_build=72
    )
    store = WireStore(tmp_path / "planted")
    wire = Recorder(store)
    sent = {"searchName": "GenesByNothing", "searchConfig": {"parameters": {}}}
    wire.add("POST", STEPS, sent, {"id": 227426999})
    wire.add("GET", f"{STEPS}/227426999", response={"id": 227426999})
    wire.cassette()

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store, judging=True)

    (state,) = report.families
    assert (state.sent, state.miss, state.unfed, state.differs) == (2, 1, 1, 0)


def test_a_judging_addon_is_never_served(tmp_path: Path) -> None:
    with Snapshot(_snapshot(tmp_path)) as snapshot:
        judging = JudgingAddon(snapshot, frozenset({PLASMO}))

        with pytest.raises(ValueError, match="a judge proxy is never served"):
            served(judging.mode)


def test_every_serving_mode_is_served() -> None:
    assert [served(mode) for mode in ("replay", "record", "answer")] == [
        "replay",
        "record",
        "answer",
    ]


def test_the_eda_listings_are_judged_without_user_studies(tmp_path: Path) -> None:
    store = WireStore(tmp_path / "recorded")
    wire = Recorder(store)
    permissions = {
        "perDataset": {
            "DS_1": {"studyId": "STUDY_1", "isUserStudy": False},
            "EDAUD_2": {"studyId": "STUDY_2", "isUserStudy": True},
        }
    }
    wire.add("GET", "/eda/permissions", response=permissions)
    wire.cassette()
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store, judging=True)

    (state,) = report.families
    assert (state.equal, state.differs) == (1, 0)


def test_a_cassette_inside_an_earlier_deploys_window_goes_to_that_deploy(
    tmp_path: Path,
) -> None:
    store = WireStore(tmp_path / "recorded")
    for name, hour, page, listed in (
        ("t/a", 1, _page("a1"), b"[1]"),
        ("t/b", 2, None, b"[1]"),
        ("t/c", 3, _page("a1"), b"[1]"),
        ("t/d", 4, _page("b2"), b"[2]"),
    ):
        wire = Recorder(store)
        if page is not None:
            wire.add_raw("GET", "/plasmo.qa/app", None, page)
        wire.add_raw("GET", CATALOG, None, listed)
        made = wire.cassette(name)
        store.write_cassette(
            made.model_copy(
                update={
                    "header": made.header.model_copy(
                        update={"recorded_at": datetime(2026, 12, 1, hour, tzinfo=UTC)}
                    )
                }
            )
        )
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store)

    (keyed,) = report.families
    assert (keyed.other_build, keyed.differs) == (5, 0)


def _raced(store: WireStore) -> list[Race]:
    listed = store.read_cassette("t/one")
    assert listed is not None
    return [Race(cassette="t/one", seq=listed.exchanges[-1].seq, kind="order")]


def _list_tally(report: ConformReport) -> HandlerTally:
    (state,) = [tally for tally in report.families if tally.family == "state"]
    return state.handlers["GET /users/{u}/strategies"]


def _two_listed(tmp_path: Path) -> WireStore:
    write_snapshot(
        [_two(tmp_path / "recorded", [214698001, 214698000])],
        PLASMO,
        tmp_path / "snap",
        assume_build=72,
    )
    return _two(tmp_path / "listed", [214698000, 214698001])


def test_a_named_race_excuses_a_list_in_another_order(tmp_path: Path) -> None:
    store = _two_listed(tmp_path)

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store, judging=True, races=_raced(store))

    (state,) = [tally for tally in report.families if tally.family == "state"]
    assert (state.differs, state.exempt) == (0, 1)


def test_a_named_race_excuses_no_other_list_difference(tmp_path: Path) -> None:
    _listed(tmp_path / "recorded", [214698000])
    write_snapshot(
        [WireStore(tmp_path / "recorded")], PLASMO, tmp_path / "snap", assume_build=72
    )
    store = _listed(tmp_path / "listed", [])

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store, judging=True, races=_raced(store))

    (state,) = [tally for tally in report.families if tally.family == "state"]
    assert (state.differs, state.exempt, _list_tally(report).differs) == (1, 0, 1)


def test_the_conform_command_reads_the_races_from_a_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = _two_listed(tmp_path)
    races = tmp_path / "races.json"
    races.write_text(json.dumps([race.model_dump() for race in _raced(store)]))

    with pytest.raises(SystemExit):
        main(
            [
                "conform",
                f"--snapshot={tmp_path / 'snap'}",
                f"--wire={tmp_path / 'listed'}",
                "--judging",
                f"--races={races}",
            ]
        )

    (state,) = [
        line
        for line in capsys.readouterr().out.splitlines()
        if line.startswith("state:")
    ]
    assert state.endswith(
        "differs 0, miss 0, halted 0, slow 0, other build 0, unfed 0, exempt 1"
    )


def test_every_family_is_reported_per_shape(tmp_path: Path) -> None:
    snap = _snapshot(tmp_path)

    with Snapshot(snap) as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "recorded"), judging=True)

    shapes = {
        tally.family: {
            name: (one.sent, one.judged()) for name, one in tally.handlers.items()
        }
        for tally in report.families
    }
    assert shapes["keyed"] == {"GET /record-types/{rt}/searches": (1, 1)}
    assert set(shapes) == {tally.family for tally in report.families}
    assert all(shapes[family] for family in shapes)


@pytest.mark.parametrize(("required", "code"), [([], None), (["--require-judged"], 1)])
def test_the_conform_command_can_require_every_state_handler_judged(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    required: list[str],
    code: int | None,
) -> None:
    snap = _snapshot(tmp_path)
    argv = ["conform", f"--snapshot={snap}", f"--wire={tmp_path / 'recorded'}"]

    if code is None:
        main([*argv, "--judging", *required])
    else:
        with pytest.raises(SystemExit) as stopped:
            main([*argv, "--judging", *required])
        assert stopped.value.code == code

    assert "state handlers never judged: none" not in capsys.readouterr().out


_PF = "Plasmodium falciparum 3D7"
_TAXON_TABULAR = f"{SERVICE}/record-types/transcript/searches/GenesByTaxon/reports"


def _attribute_wire(root: Path, second: str | None, first: str = "2") -> WireStore:
    store = WireStore(root)
    wire = Recorder(store)
    columns = ["gene_source_id", "source_id", "project_id", "organism", "tm_count"]
    rows = [
        ["PF3D7_0000001", "PF3D7_0000001.1", "PlasmoDB", _PF, first],
        ["PF3D7_0000002", "PF3D7_0000002.1", "PlasmoDB", _PF, "N/A"],
    ]
    wire.add_raw(
        "POST",
        f"{_TAXON_TABULAR}/attributesTabular",
        {
            "searchConfig": {"parameters": {"organism": f'["{_PF}"]'}},
            "reportConfig": {
                "attributes": columns,
                "includeHeader": True,
                "attachmentType": "text",
            },
        },
        "\n".join("\t".join(row) for row in [columns, *rows]).encode(),
    )
    body = _body(
        [("PF3D7_0000001", "PF3D7_0000001.1"), ("PF3D7_0000002", "PF3D7_0000002.1")]
    )
    records = body["records"]
    assert isinstance(records, list)
    for record, value in zip(records, ["2", second], strict=True):
        assert isinstance(record, dict)
        record["attributes"] = {"primary_key": record["displayName"], "tm_count": value}
    sent = {
        "searchConfig": {"parameters": SIGNALP_VALUES},
        "reportConfig": {
            "attributes": ["primary_key", "tm_count"],
            "pagination": {"offset": 0, "numRecords": 10},
        },
    }
    wire.add("POST", REPORT, sent, body)
    wire.cassette()
    return store


@pytest.mark.parametrize(("second", "admissible"), [(None, ["tm_count"]), ("N/A", [])])
def test_conform_admits_an_attribute_its_standard_reports_show_equal(
    tmp_path: Path, second: str | None, admissible: list[str]
) -> None:
    store = _attribute_wire(tmp_path / "recorded", second)
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store)

    assert report.attributes["tm_count"].compared == 2
    assert report.admissible() == admissible


def test_a_snapshot_admits_what_a_conform_report_shows_equal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _attribute_wire(tmp_path / "recorded", None)
    write_snapshot(
        [WireStore(tmp_path / "recorded")], PLASMO, tmp_path / "first", assume_build=72
    )
    shown = tmp_path / "conform.json"
    main(
        [
            "conform",
            f"--snapshot={tmp_path / 'first'}",
            f"--wire={tmp_path / 'recorded'}",
            f"--report-out={shown}",
        ]
    )
    main(
        [
            "bench-snapshot",
            f"--wire={tmp_path / 'recorded'}",
            f"--site={PLASMO}",
            f"--out={tmp_path / 'admitting'}",
            "--assume-build=72",
            f"--admit-from={shown}",
        ]
    )
    capsys.readouterr()

    with Snapshot(tmp_path / "admitting") as snapshot:
        assert snapshot.manifest.admitted == ["tm_count"]
    with Snapshot(tmp_path / "first") as snapshot:
        assert snapshot.manifest.admitted == []


def _deleted_in_flight(
    root: Path, recorded: list[int], *, between: bool = False
) -> WireStore:
    store = _two(root, [214698001, 214698000])
    cassette = store.read_cassette("t/one")
    assert cassette is not None
    wire = Recorder(store)
    *made, listed = cassette.exchanges
    wire.exchanges = list(made)
    wire.add("DELETE", f"{STRATEGIES}/214698001", status=204)
    if between:
        wire.add("GET", CATALOG, response=[{"urlSegment": GO}])
    body = json.loads(store.read_body(listed.response or ""))
    assert isinstance(body, list)
    kept = [item for item in body if item["strategyId"] in recorded]
    wire.add("GET", STRATEGIES, response=kept)
    wire.cassette()
    return store


def _in_flight(store: WireStore) -> list[Race]:
    listed = store.read_cassette("t/one")
    assert listed is not None
    return [
        Race(cassette="t/one", seq=listed.exchanges[-1].seq, kind="in_flight_delete")
    ]


@pytest.mark.parametrize(
    ("recorded", "between", "differs", "exempt"),
    [
        ([214698001, 214698000], False, 0, 1),
        ([214698001, 214698000], True, 1, 0),
        ([214698000], False, 0, 0),
    ],
)
def test_an_in_flight_delete_excuses_only_the_deleted_strategy(
    tmp_path: Path, recorded: list[int], between: bool, differs: int, exempt: int
) -> None:
    store = _deleted_in_flight(tmp_path / "recorded", recorded, between=between)
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store, judging=True, races=_in_flight(store))

    (state,) = [tally for tally in report.families if tally.family == "state"]
    assert (state.differs, state.exempt) == (differs, exempt)


def test_an_in_flight_delete_excuses_no_other_field(tmp_path: Path) -> None:
    store = _deleted_in_flight(tmp_path / "recorded", [214698001, 214698000])
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)
    cassette = store.read_cassette("t/one")
    assert cassette is not None
    *made, listed = cassette.exchanges
    body = json.loads(store.read_body(listed.response or ""))
    assert isinstance(body, list)
    for item in body:
        item["name"] = "renamed"
    wire = Recorder(store)
    wire.exchanges = list(made)
    wire.add("GET", STRATEGIES, response=body)
    wire.cassette()

    with Snapshot(tmp_path / "snap") as snapshot:
        report = conform(snapshot, store, judging=True, races=_in_flight(store))

    (state,) = [tally for tally in report.families if tally.family == "state"]
    assert (state.differs, state.exempt) == (1, 0)


def test_a_snapshot_refuses_evidence_from_other_facts(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _attribute_wire(tmp_path / "compared", None)
    _attribute_wire(tmp_path / "other", None, first="9")
    write_snapshot(
        [WireStore(tmp_path / "compared")], PLASMO, tmp_path / "first", assume_build=72
    )
    shown = tmp_path / "conform.json"
    main(
        [
            "conform",
            f"--snapshot={tmp_path / 'first'}",
            f"--wire={tmp_path / 'compared'}",
            f"--report-out={shown}",
        ]
    )
    capsys.readouterr()

    with pytest.raises(SystemExit, match="the admission evidence is for facts "):
        main(
            [
                "bench-snapshot",
                f"--wire={tmp_path / 'other'}",
                f"--site={PLASMO}",
                f"--out={tmp_path / 'admitting'}",
                "--assume-build=72",
                f"--admit-from={shown}",
            ]
        )
    assert not (tmp_path / "admitting").exists()


def test_a_report_without_attribute_evidence_is_refused(tmp_path: Path) -> None:
    with Snapshot(_snapshot(tmp_path)) as snapshot:
        report = conform(snapshot, WireStore(tmp_path / "recorded"))
    written = report.model_dump(mode="json", exclude={"attributes"})

    with pytest.raises(ValidationError, match="attributes"):
        ConformReport.model_validate(written)


def test_a_manifest_without_admitted_attributes_is_refused(tmp_path: Path) -> None:
    with Snapshot(_snapshot(tmp_path)) as snapshot:
        written = snapshot.manifest.model_dump(mode="json", exclude={"admitted"})

    with pytest.raises(ValidationError, match="admitted"):
        SnapshotManifest.model_validate(written)
