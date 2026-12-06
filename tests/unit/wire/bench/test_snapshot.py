import gzip
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest
from tests.unit.wire.bench._wire import (
    PLASMO,
    RECORDED_AT,
    SERVICE,
    SIGNALP,
    SIGNALP_VALUES,
    TM,
    TM_VALUES,
    TOXO,
    Recorder,
    report,
)

from veupathdb.testing.wire import Cassette, CassetteHeader, WireStore
from veupathdb.testing.wire.__main__ import main
from veupathdb.testing.wire.bench.facts import FactStore
from veupathdb.testing.wire.bench.leaf_key import leaf_key
from veupathdb.testing.wire.bench.records import Counts
from veupathdb.testing.wire.bench.snapshot import (
    FACTS,
    KEYED,
    MANIFEST,
    Snapshot,
    SnapshotManifest,
    SnapshotRefusedError,
    keyed_store,
    state_store,
    write_snapshot,
)

CATALOG = f"{SERVICE}/record-types/transcript/searches"
RECORD_TYPE = f"{SERVICE}/record-types/transcript"
COUNT_ONLY = {"pagination": {"offset": 0, "numRecords": 0}}


def _write(
    store: WireStore,
    recorder: Recorder,
    name: str,
    at_hours: int = 0,
    builds: dict[str, int] | None = None,
) -> None:
    store.write_cassette(
        Cassette(
            header=CassetteHeader(
                cassette=name,
                recorded_at=RECORDED_AT + timedelta(hours=at_hours),
                builds={PLASMO: 72} if builds is None else builds,
            ),
            exchanges=recorder.exchanges,
        )
    )


def _input(
    root: Path,
    catalog: object,
    name: str = "t/one",
    at_hours: int = 0,
    store: WireStore | None = None,
) -> WireStore:
    wire_store = store or WireStore(root)
    wire = Recorder(wire_store)
    wire.add("GET", CATALOG, response=catalog)
    _write(wire_store, wire, name, at_hours)
    return wire_store


def _counted(store: WireStore, search: str, values: dict[str, str], n: int) -> None:
    wire = Recorder(store)
    wire.add(
        "POST",
        f"{SERVICE}/record-types/transcript/searches/{search}/reports/standard",
        {"searchConfig": {"parameters": values}, "reportConfig": COUNT_ONLY},
        report([], n, n),
    )
    _write(store, wire, f"counts/{search}")


def _manifest(snap: Path) -> SnapshotManifest:
    return SnapshotManifest.model_validate_json((snap / MANIFEST).read_text())


def test_a_snapshot_holds_the_keyed_exchanges_of_its_host(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    wire = Recorder(store)
    wire.add("GET", RECORD_TYPE, response=["transcript"])
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    _write(store, wire, "t/two")
    toxo = Recorder(store, TOXO)
    toxo.add("GET", "/toxo.qa/service/record-types/transcript", response=["transcript"])
    _write(store, toxo, "t/toxo")

    write_snapshot([store], PLASMO, tmp_path / "snap")

    keyed = keyed_store(tmp_path / "snap")
    held = {exchange.path: exchange for exchange in keyed}
    assert sorted(held) == [RECORD_TYPE, CATALOG]
    assert keyed.body(held[CATALOG]) == b'[{"urlSegment": "GenesWithSignalPeptide"}]'
    assert _manifest(tmp_path / "snap").keyed == 2


def test_a_snapshot_holds_the_state_exchanges_of_its_host(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    wire = Recorder(store)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    wire.add("DELETE", f"{SERVICE}/users/900000001/strategies/9", status=204)
    _write(store, wire, "t/two")
    toxo = Recorder(store, TOXO)
    toxo.add("POST", "/toxo.qa/service/users/900000001/steps", {}, {"id": 8})
    _write(store, toxo, "t/toxo")

    write_snapshot([store], PLASMO, tmp_path / "snap")

    state = state_store(tmp_path / "snap")
    held = [(exchange.method, exchange.path) for exchange in state]
    assert held == [
        ("POST", f"{SERVICE}/users/900000001/steps"),
        ("DELETE", f"{SERVICE}/users/900000001/strategies/9"),
    ]
    assert state.body(next(iter(state))) == b'{"id": 7}'


def test_a_seed_answer_outside_the_snapshot_has_no_body(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    wire = Recorder(store)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    _write(store, wire, "t/two")
    write_snapshot([store], PLASMO, tmp_path / "snap")
    other = WireStore(tmp_path / "b")
    elsewhere = Recorder(other)
    elsewhere.step(8, SIGNALP, SIGNALP_VALUES)

    assert state_store(tmp_path / "snap").body(elsewhere.exchanges[0]) is None


def test_a_snapshot_holds_the_record_type_of_each_search(tmp_path: Path) -> None:
    store = WireStore(tmp_path / "a")
    _counted(store, SIGNALP, SIGNALP_VALUES, 3)

    write_snapshot([store], PLASMO, tmp_path / "snap")

    with Snapshot(tmp_path / "snap") as snapshot:
        assert snapshot.record_types == {SIGNALP: "transcript"}


def test_two_inputs_that_place_a_search_under_two_record_types_are_refused(
    tmp_path: Path,
) -> None:
    first = WireStore(tmp_path / "a")
    _counted(first, SIGNALP, SIGNALP_VALUES, 3)
    second = WireStore(tmp_path / "b")
    wire = Recorder(second)
    wire.add("GET", f"{SERVICE}/record-types/gene/searches/{SIGNALP}", response={})
    _write(second, wire, "t/gene")

    with pytest.raises(ValueError, match=SIGNALP):
        write_snapshot([first, second], PLASMO, tmp_path / "snap")


def test_two_inputs_that_answer_one_key_differently_are_refused(
    tmp_path: Path,
) -> None:
    first = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    second = _input(tmp_path / "b", [{"urlSegment": TM}])

    with pytest.raises(SnapshotRefusedError, match=f"GET\\|{CATALOG}"):
        write_snapshot([first, second], PLASMO, tmp_path / "snap")
    assert not (tmp_path / "snap").exists()


def test_two_inputs_that_answer_one_key_alike_are_one_answer(tmp_path: Path) -> None:
    first = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    second = _input(tmp_path / "b", [{"urlSegment": SIGNALP}])

    write_snapshot([first, second], PLASMO, tmp_path / "snap")

    assert len(list(keyed_store(tmp_path / "snap"))) == 1


def test_within_one_input_the_newest_answer_of_a_key_stands(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [{"urlSegment": TM}], "t/late", at_hours=2)
    _input(tmp_path / "a", [{"urlSegment": SIGNALP}], "t/early", store=store)

    write_snapshot([store], PLASMO, tmp_path / "snap")

    keyed = keyed_store(tmp_path / "snap")
    (exchange,) = keyed
    assert keyed.body(exchange) == b'[{"urlSegment": "GenesByTransmembraneDomains"}]'
    assert _manifest(tmp_path / "snap").superseded == 1


def test_the_snapshot_sha_is_stable(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    _counted(store, SIGNALP, SIGNALP_VALUES, 442)

    write_snapshot([store], PLASMO, tmp_path / "one")
    write_snapshot([store], PLASMO, tmp_path / "two")

    one = _manifest(tmp_path / "one")
    assert one == _manifest(tmp_path / "two")
    assert one.host == PLASMO
    assert one.build == 72
    assert [(read.build, read.assumed) for read in one.inputs] == [(72, False)]
    assert len(one.sha) == 64


def test_another_input_gives_another_sha(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    write_snapshot([store], PLASMO, tmp_path / "one")
    _counted(store, SIGNALP, SIGNALP_VALUES, 442)
    write_snapshot([store], PLASMO, tmp_path / "two")

    one, two = _manifest(tmp_path / "one"), _manifest(tmp_path / "two")
    assert one.inputs[0].sha != two.inputs[0].sha
    assert one.sha != two.sha


def test_facts_from_two_stores_merge(tmp_path: Path) -> None:
    first = _input(tmp_path / "a", [])
    _counted(first, SIGNALP, SIGNALP_VALUES, 442)
    second = _input(tmp_path / "b", [])
    _counted(second, SIGNALP, SIGNALP_VALUES, 442)
    _counted(second, TM, TM_VALUES, 900)

    write_snapshot([first, second], PLASMO, tmp_path / "snap")

    with FactStore.open(tmp_path / "snap" / FACTS) as facts:
        signalp = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        tm = facts.leaf(leaf_key("transcript", TM, TM_VALUES))
    assert signalp is not None
    assert signalp.counts == Counts(total=442, display=442)
    assert tm is not None
    assert tm.counts == Counts(total=900, display=900)


def test_facts_two_stores_read_otherwise_are_refused(tmp_path: Path) -> None:
    first = _input(tmp_path / "a", [])
    _counted(first, SIGNALP, SIGNALP_VALUES, 442)
    second = _input(tmp_path / "b", [])
    _counted(second, SIGNALP, SIGNALP_VALUES, 441)

    with pytest.raises(ValueError, match="two reads with other counts"):
        write_snapshot([first, second], PLASMO, tmp_path / "snap")
    assert not (tmp_path / "snap").exists()


def test_the_command_writes_a_snapshot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    second = _input(tmp_path / "b", [{"urlSegment": SIGNALP}])
    snap = tmp_path / "snap"

    main(
        [
            "bench-snapshot",
            "--wire",
            str(first.root),
            "--wire",
            str(second.root),
            "--site",
            PLASMO,
            "--out",
            str(snap),
        ]
    )

    sha = _manifest(snap).sha
    assert capsys.readouterr().out == f"snapshot {snap}: 1 keyed, sha {sha}\n"
    assert (snap / FACTS).is_file()
    assert (snap / KEYED).is_dir()


def test_the_command_refuses_an_out_that_exists(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [])
    (tmp_path / "snap").mkdir()

    with pytest.raises(SystemExit, match="already exists"):
        main(
            [
                "bench-snapshot",
                "--wire",
                str(store.root),
                "--site",
                PLASMO,
                "--out",
                str(tmp_path / "snap"),
            ]
        )


def test_the_command_exits_with_the_refusal(tmp_path: Path) -> None:
    first = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    second = _input(tmp_path / "b", [{"urlSegment": TM}])

    with pytest.raises(SystemExit, match="answered otherwise"):
        main(
            [
                "bench-snapshot",
                "--wire",
                str(first.root),
                "--wire",
                str(second.root),
                "--site",
                PLASMO,
                "--out",
                str(tmp_path / "snap"),
            ]
        )


def _on_build(root: Path, builds: dict[str, int], name: str = "t/b") -> WireStore:
    store = WireStore(root)
    wire = Recorder(store)
    wire.add("GET", RECORD_TYPE, response=["transcript"])
    _write(store, wire, name, builds=builds)
    return store


def test_inputs_on_two_builds_are_refused(tmp_path: Path) -> None:
    first = _input(tmp_path / "a", [])
    second = _on_build(tmp_path / "b", {PLASMO: 73})

    with pytest.raises(SnapshotRefusedError, match="builds 72 and 73"):
        write_snapshot([first, second], PLASMO, tmp_path / "snap")


def test_an_input_that_names_two_builds_is_refused(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [])
    _on_build(tmp_path / "a", {PLASMO: 73})

    with pytest.raises(SnapshotRefusedError, match="names builds 72, 73"):
        write_snapshot([store], PLASMO, tmp_path / "snap")


def test_an_input_without_a_build_needs_an_assumed_build(tmp_path: Path) -> None:
    store = _on_build(tmp_path / "a", {})

    with pytest.raises(SnapshotRefusedError, match="names no build"):
        write_snapshot([store], PLASMO, tmp_path / "snap")
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)

    manifest = _manifest(tmp_path / "snap")
    assert manifest.build == 72
    assert [(read.build, read.assumed) for read in manifest.inputs] == [(72, True)]


def test_an_assumed_build_must_agree_with_a_named_one(tmp_path: Path) -> None:
    named = _input(tmp_path / "a", [])
    unnamed = _on_build(tmp_path / "b", {})

    with pytest.raises(SnapshotRefusedError, match="builds 72 and 73"):
        write_snapshot([named, unnamed], PLASMO, tmp_path / "snap", assume_build=73)


def test_an_assumed_build_changes_the_sha(tmp_path: Path) -> None:
    store = _on_build(tmp_path / "a", {})
    write_snapshot([store], PLASMO, tmp_path / "one", assume_build=72)
    write_snapshot([store], PLASMO, tmp_path / "two", assume_build=73)

    assert _manifest(tmp_path / "one").sha != _manifest(tmp_path / "two").sha


def test_a_snapshot_changed_after_writing_is_refused_on_open(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    write_snapshot([store], PLASMO, tmp_path / "snap")
    with Snapshot(tmp_path / "snap") as opened:
        assert opened.manifest.sha == _manifest(tmp_path / "snap").sha
    with FactStore.open(tmp_path / "snap" / FACTS) as facts:
        facts.put_alias_table("Plasmodium vivax P01", [("PF3D7_X", "PF3D7_0100100")])

    with pytest.raises(SnapshotRefusedError, match="does not match its manifest"):
        Snapshot(tmp_path / "snap")


def test_the_command_takes_an_assumed_build(tmp_path: Path) -> None:
    store = _on_build(tmp_path / "a", {})

    main(
        [
            "bench-snapshot",
            "--wire",
            str(store.root),
            "--site",
            PLASMO,
            "--out",
            str(tmp_path / "snap"),
            "--assume-build",
            "72",
        ]
    )

    assert _manifest(tmp_path / "snap").inputs[0].assumed


def test_a_body_replaced_after_writing_is_refused_on_open(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    write_snapshot([store], PLASMO, tmp_path / "snap")
    (body,) = (tmp_path / "snap" / KEYED / "bodies").rglob("*.gz")
    body.write_bytes(gzip.compress(b'[{"urlSegment": "SOMETHING_ELSE"}]'))

    with pytest.raises(ValueError, match="does not match its hash"):
        Snapshot(tmp_path / "snap")


def test_the_sha_does_not_depend_on_the_order_of_the_inputs(tmp_path: Path) -> None:
    first = _input(tmp_path / "a", [])
    _counted(first, SIGNALP, SIGNALP_VALUES, 442)
    second = _input(tmp_path / "b", [])
    wire = Recorder(second)
    wire.step(7, TM, TM_VALUES)
    _write(second, wire, "t/step")

    write_snapshot([first, second], PLASMO, tmp_path / "one")
    write_snapshot([second, first], PLASMO, tmp_path / "two")

    assert _manifest(tmp_path / "one") == _manifest(tmp_path / "two")


def test_a_step_of_a_transform_defined_in_another_input_is_no_leaf(
    tmp_path: Path,
) -> None:
    span = "GenesBySpanLogic"
    values = {"span_a": "", "span_b": "", "span_operation": "overlap"}
    defining = WireStore(tmp_path / "a")
    wire = Recorder(defining)
    wire.add(
        "GET",
        f"{CATALOG}/{span}",
        response={
            "searchData": {
                "urlSegment": span,
                "parameters": [
                    {"name": "span_a", "type": "input-step"},
                    {"name": "span_b", "type": "input-step"},
                    {"name": "span_operation", "type": "single-pick-vocabulary"},
                ],
            }
        },
    )
    _write(defining, wire, "t/defining")
    stepping = WireStore(tmp_path / "b")
    wire = Recorder(stepping)
    wire.add(
        "POST",
        f"{CATALOG}/{span}/reports/standard",
        {"searchConfig": {"parameters": values}, "reportConfig": COUNT_ONLY},
        report([], 4, 4),
    )
    wire.step(5, span, values)
    wire.add(
        "POST",
        f"{SERVICE}/users/900000001/steps/5/reports/standard",
        {"reportConfig": COUNT_ONLY},
        report([], 1, 1),
    )
    _write(stepping, wire, "t/step")

    write_snapshot([defining, stepping], PLASMO, tmp_path / "snap")

    with Snapshot(tmp_path / "snap") as snapshot:
        leaf = snapshot.facts.leaf(leaf_key("transcript", span, values))
    assert leaf is not None
    assert leaf.counts == Counts(total=4, display=4)


def test_the_facts_of_a_snapshot_are_read_only(tmp_path: Path) -> None:
    store = _input(tmp_path / "a", [{"urlSegment": SIGNALP}])
    write_snapshot([store], PLASMO, tmp_path / "snap")

    with (
        Snapshot(tmp_path / "snap") as snapshot,
        pytest.raises(sqlite3.OperationalError, match="readonly"),
    ):
        snapshot.facts.put_site_organisms(["Plasmodium falciparum 3D7"])
