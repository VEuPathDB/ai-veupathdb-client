from collections.abc import Sequence
from pathlib import Path

import pytest
from tests.unit.wire.bench._pilot_wire import (
    A1,
    A2,
    B1,
    C1,
    DIFFERING,
    EQUAL,
    OVER_A_CUT,
    PAIRED,
    PF,
    PV,
    PilotTree,
    pilot_store,
)
from tests.unit.wire.bench._wire import PLASMO

from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.__main__ import main
from veupathdb.testing.wire.bench.facts import FactStore, OrthologRead
from veupathdb.testing.wire.bench.fill import FillLeft
from veupathdb.testing.wire.bench.from_recordings import facts_from_wire
from veupathdb.testing.wire.bench.pilot_check import PilotReport, pilot_check
from veupathdb.testing.wire.bench.plan import load_plan

CLEAN = (EQUAL, PAIRED)
PAGE_DIFFERS = "recorded page of 1 at offset 1 differs from the evaluated page of 0"
CUT = f"ortholog read cut: {PF} -> {PV} syntenic=yes"
RULE = "of computed nodes by gene_source_id, source_id, project_id ascending"
NONE_LEFT = FillLeft()


def _report(
    tmp_path: Path,
    trees: Sequence[PilotTree],
    left: FillLeft | None = NONE_LEFT,
    dropped: Sequence[str] = (),
) -> PilotReport:
    store = pilot_store(tmp_path, trees, left, dropped)
    out = tmp_path / "facts.sqlite"
    facts_from_wire([store], PLASMO, out)
    plan = load_plan(WireStore(tmp_path / "plan"))
    with FactStore.open(out) as facts:
        return pilot_check(store, plan, PLASMO, facts)


def _of(report: PilotReport, cassette: str) -> list[tuple[int, str, str, str]]:
    return [
        (v.seq, v.kind, v.outcome, v.detail)
        for v in report.verdicts
        if v.cassette == cassette
    ]


def _tree(at: int) -> str:
    return f"bench/trees/{at:03d}"


def _order(lines: list[str]) -> list[str]:
    return [line for line in lines if line.startswith("order of")]


def test_an_equal_tree_is_equal_in_ids_and_counts(tmp_path: Path) -> None:
    report = _report(tmp_path, CLEAN)

    assert _of(report, _tree(0)) == [
        (4, "step_count", "equal", "transcripts 4, genes 3"),
        (4, "step_ids", "equal", "4 transcripts"),
        (5, "step_count", "equal", "transcripts 4, genes 3"),
        (5, "page", "equal", "page of 3 at offset 1"),
    ]
    assert _of(report, _tree(1)) == [
        (3, "orthologs", "equal", "transcripts 1, genes 1"),
        (3, "step_ids", "equal", "1 transcripts"),
        (4, "orthologs", "equal", "transcripts 1, genes 1"),
        (4, "step_ids", "equal", "1 transcripts"),
    ]


def test_a_pilot_of_equal_answers_is_clean(tmp_path: Path) -> None:
    report = _report(tmp_path, CLEAN)

    assert report.problems() == []
    assert report.lines()[-1] == "pilot clean"


def test_a_differing_tree_differs_and_the_pilot_is_not_clean(tmp_path: Path) -> None:
    report = _report(tmp_path, (EQUAL, DIFFERING))

    counted = "recorded transcripts 2, genes 2; evaluated transcripts 1, genes 1"
    ids = "1 recorded transcripts not evaluated, 0 evaluated transcripts not recorded"
    assert _of(report, _tree(1)) == [
        (4, "step_count", "differs", counted),
        (4, "step_ids", "differs", ids),
        (5, "step_count", "differs", counted),
        (5, "page", "differs", PAGE_DIFFERS),
    ]
    assert f"differs {_tree(1)} 4 step_ids {ids}" in report.lines()
    assert report.problems() == ["4 verdicts differ"]
    assert report.lines()[-1] == "pilot not clean: 4 verdicts differ"


def test_the_order_lines_count_whole_reads_and_pages_apart(tmp_path: Path) -> None:
    assert _order(_report(tmp_path / "a", CLEAN).lines()) == [
        f"order of whole reads {RULE}: 2 match, 0 mismatch, 2 uninformative",
        f"order of pages {RULE}: 1 match, 0 mismatch, 0 uninformative",
    ]
    assert _order(_report(tmp_path / "b", (EQUAL, DIFFERING)).lines()) == [
        f"order of whole reads {RULE}: 2 match, 1 mismatch, 0 uninformative",
        f"order of pages {RULE}: 1 match, 1 mismatch, 0 uninformative",
    ]


def test_a_reversed_order_with_an_empty_page_never_matches(tmp_path: Path) -> None:
    reversed_tree = EQUAL.model_copy(
        update={"recorded": [C1, B1, A2, A1], "offset": 10}
    )

    lines = _report(tmp_path, (reversed_tree,)).lines()

    assert _order(lines) == [
        f"order of whole reads {RULE}: 1 match, 1 mismatch, 0 uninformative",
        f"order of pages {RULE}: 0 match, 0 mismatch, 1 uninformative",
    ]


def test_a_threshold_sample_is_judged_in_ids_and_counts(tmp_path: Path) -> None:
    report = _report(tmp_path, CLEAN)

    assert _of(report, "bench/thresholds/000") == [
        (0, "leaf_count", "equal", "transcripts 2, genes 2"),
        (0, "step_ids", "equal", "2 transcripts"),
    ]


def test_the_self_pairs_answer_the_input_gene_questions(tmp_path: Path) -> None:
    lines = _report(tmp_path, CLEAN).lines()

    asked = [line for line in lines if line.startswith("orthology")]
    assert asked == [
        (
            f"orthology {PF} -> {PF} syntenic=yes:"
            " the input gene comes back for 3 of 4 input genes"
        ),
        (
            f"orthology {PF} -> {PF} syntenic=no:"
            " the input gene comes back for 4 of 4 input genes"
        ),
        (
            f"orthology {PV} -> {PV} syntenic=yes:"
            " the input gene comes back for 2 of 2 input genes"
        ),
        (
            f"orthology {PV} -> {PV} syntenic=no:"
            " the input gene comes back for 2 of 2 input genes"
        ),
    ]


def test_a_self_pair_not_read_has_no_answer(tmp_path: Path) -> None:
    report = _report(tmp_path, CLEAN, dropped=["bench/pairs/00-"])

    read = f"{PF} -> {PF} syntenic=yes"
    pair = "bench/pairs/00-plasmodium-falciparum-3d7--plasmodium-falciparum-3d7--yes"
    assert f"orthology {read}: outside, ortholog read missing: {read}" in (
        report.lines()
    )
    assert report.problems() == [
        f"the filled store lacks 1 planned cassettes: {pair}",
        f"the self pair {read} has no measured answer: ortholog read missing: {read}",
    ]


def test_a_planned_organism_without_its_universe_is_named(tmp_path: Path) -> None:
    report = _report(tmp_path, CLEAN, dropped=["bench/universe/1-"])

    missing = f"record universe of {PV}"
    assert f"orthology {PV} -> {PV} syntenic=yes: outside, {missing}" in (
        report.lines()
    )
    assert report.problems()[1:] == [
        f"the self pair {PV} -> {PV} syntenic=yes has no measured answer: {missing}",
        f"the self pair {PV} -> {PV} syntenic=no has no measured answer: {missing}",
    ]


def test_a_stopped_fill_that_lacks_planned_trees_is_not_clean(tmp_path: Path) -> None:
    report = _report(tmp_path, CLEAN, dropped=[_tree(1)])

    assert report.problems() == [
        f"the filled store lacks 1 planned cassettes: {_tree(1)}"
    ]


def test_a_store_without_fill_left_is_not_clean(tmp_path: Path) -> None:
    report = _report(tmp_path, CLEAN, left=None)

    assert report.problems() == ["fill-left.json is absent"]


def test_a_tree_over_a_cut_pair_is_outside_with_the_cut_reason(
    tmp_path: Path,
) -> None:
    report = _report(tmp_path, (EQUAL, OVER_A_CUT))

    assert _of(report, _tree(1)) == [
        (3, "orthologs", "outside", CUT),
        (3, "step_ids", "outside", CUT),
        (4, "orthologs", "outside", CUT),
        (4, "step_ids", "outside", CUT),
    ]
    assert report.problems() == ["4 verdicts are outside"]


def test_leftovers_are_printed_and_the_pilot_is_not_clean(tmp_path: Path) -> None:
    left = FillLeft(remaining=["strategies/5003"], possible=["bench/trees/000 seq 2"])
    report = _report(tmp_path, CLEAN, left)

    lines = report.lines()
    assert "fill-left remaining: strategies/5003" in lines
    assert "fill-left possible leftovers: bench/trees/000 seq 2" in lines
    assert report.problems() == [
        "the fill left 1 on the account",
        "the fill left 1 possible leftovers",
    ]


def _command(store: WireStore, root: Path, *extra: str) -> list[str]:
    return [
        "bench-pilot-check",
        "--wire",
        str(store.root),
        "--plan",
        str(root / "plan"),
        "--site",
        PLASMO,
        *extra,
    ]


def test_the_command_checks_a_clean_pilot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = pilot_store(tmp_path, CLEAN, NONE_LEFT)
    facts = tmp_path / "kept.sqlite"

    main(_command(store, tmp_path, "--facts", str(facts)))

    printed = capsys.readouterr().out.splitlines()
    assert printed[-1] == "pilot clean"
    assert "step_ids equal 4" in printed
    assert facts.is_file()


def test_the_command_refuses_a_facts_path_that_exists(tmp_path: Path) -> None:
    store = pilot_store(tmp_path, CLEAN, NONE_LEFT)
    facts = tmp_path / "kept.sqlite"
    facts.write_bytes(b"")

    with pytest.raises(SystemExit, match="already exists"):
        main(_command(store, tmp_path, "--facts", str(facts)))


def test_the_command_exits_non_zero_on_leftovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = pilot_store(tmp_path, CLEAN, FillLeft(remaining=["strategies/5003"]))

    with pytest.raises(SystemExit) as stopped:
        main(_command(store, tmp_path))

    assert stopped.value.code == 1
    printed = capsys.readouterr().out.splitlines()
    assert printed[-1] == "pilot not clean: the fill left 1 on the account"


def _empty_universe(tmp_path: Path, pair_read: bool) -> PilotReport:
    dropped = ["bench/universe/1-", *(f"bench/pairs/0{at}-" for at in (2, 3, 6, 7))]
    store = pilot_store(tmp_path, (EQUAL,), NONE_LEFT, dropped)
    out = tmp_path / "facts.sqlite"
    facts_from_wire([store], PLASMO, out)
    plan = load_plan(WireStore(tmp_path / "plan"))
    with FactStore.open(out) as facts:
        facts.put_universe([PV], [])
        if pair_read:
            for syntenic in (True, False):
                read = OrthologRead(source=PV, target=PV, syntenic=syntenic)
                facts.put_relations(read, [])
        return pilot_check(store, plan, PLASMO, facts)


def test_an_empty_universe_without_its_pair_read_is_unmeasured(
    tmp_path: Path,
) -> None:
    report = _empty_universe(tmp_path, pair_read=False)

    read = f"{PV} -> {PV} syntenic=yes"
    assert f"orthology {read}: outside, ortholog read missing: {read}" in (
        report.lines()
    )
    assert (
        f"the self pair {read} has no measured answer: ortholog read missing: {read}"
    ) in report.problems()


def test_an_empty_universe_with_its_pair_read_is_unmeasured(tmp_path: Path) -> None:
    report = _empty_universe(tmp_path, pair_read=True)

    empty = f"record universe of {PV} holds no genes"
    assert f"orthology {PV} -> {PV} syntenic=no: outside, {empty}" in report.lines()
    assert (
        f"the self pair {PV} -> {PV} syntenic=no has no measured answer: {empty}"
    ) in report.problems()


def test_a_sorted_page_is_outside_and_the_pilot_is_not_clean(tmp_path: Path) -> None:
    sorting = [{"attributeName": "gene", "direction": "ASC"}]
    sorted_tree = EQUAL.model_copy(update={"sorting": sorting})

    report = _report(tmp_path, (sorted_tree,))

    assert (5, "page", "outside", "a page read under its own sorting") in _of(
        report, _tree(0)
    )
    assert report.problems() == ["1 verdicts are outside"]


def test_a_whole_read_is_ordered_against_the_records_qa_returned(
    tmp_path: Path,
) -> None:
    short = EQUAL.model_copy(update={"recorded": [A2, B1, C1], "offset": 0})

    lines = _report(tmp_path, (short,)).lines()

    assert _order(lines)[0] == (
        f"order of whole reads {RULE}: 3 match, 0 mismatch, 0 uninformative"
    )
