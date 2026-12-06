from collections.abc import Sequence
from pathlib import Path

import pytest
from tests.unit.wire.bench._pilot_wire import (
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

from veupathdb.testing.wire.__main__ import main
from veupathdb.testing.wire.bench.facts import FactStore
from veupathdb.testing.wire.bench.fill import FillLeft
from veupathdb.testing.wire.bench.from_recordings import facts_from_wire
from veupathdb.testing.wire.bench.pilot_check import PilotReport, pilot_check

CLEAN = (EQUAL, PAIRED)
ORDER = "record order of the answer"
CUT = f"ortholog read cut: {PF} -> {PV} syntenic=yes"


def _report(
    tmp_path: Path,
    trees: Sequence[PilotTree],
    left: FillLeft | None = None,
    dropped: Sequence[str] = (),
) -> PilotReport:
    store = pilot_store(tmp_path, trees, left, dropped)
    out = tmp_path / "facts.sqlite"
    facts_from_wire(store, PLASMO, out)
    with FactStore.open(out) as facts:
        return pilot_check(store, PLASMO, facts)


def _of(report: PilotReport, cassette: str) -> list[tuple[int, str, str, str]]:
    return [
        (v.seq, v.kind, v.outcome, v.detail)
        for v in report.verdicts
        if v.cassette == cassette
    ]


def _tree(at: int) -> str:
    return f"bench/trees/{at:03d}"


def test_an_equal_tree_is_equal_in_ids_and_counts(tmp_path: Path) -> None:
    report = _report(tmp_path, CLEAN)

    assert _of(report, _tree(0)) == [
        (4, "step_count", "equal", "transcripts 4, genes 3"),
        (4, "step_ids", "equal", "4 transcripts"),
        (5, "step_count", "equal", "transcripts 4, genes 3"),
        (5, "page", "outside", ORDER),
    ]
    assert _of(report, _tree(1)) == [
        (3, "orthologs", "equal", "transcripts 1, genes 1"),
        (3, "step_ids", "equal", "1 transcripts"),
        (4, "orthologs", "equal", "transcripts 1, genes 1"),
        (4, "step_ids", "equal", "1 transcripts"),
    ]


def test_a_pilot_of_equal_answers_is_clean(tmp_path: Path) -> None:
    report = _report(tmp_path, CLEAN, FillLeft())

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
        (5, "page", "outside", ORDER),
    ]
    assert f"differs {_tree(1)} 4 step_ids {ids}" in report.lines()
    assert report.problems() == ["3 verdicts differ"]
    assert report.lines()[-1] == "pilot not clean: 3 verdicts differ"


def test_the_report_counts_pages_the_primary_key_order_would_match(
    tmp_path: Path,
) -> None:
    report = _report(tmp_path, (EQUAL, DIFFERING))

    assert (
        "page order gene_source_id, source_id, project_id ascending:"
        " 1 of 2 recorded pages of computed nodes match"
    ) in report.lines()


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
    assert f"orthology {read}: outside, ortholog read missing: {read}" in (
        report.lines()
    )
    assert report.problems() == [f"the self pair {read} has no measured answer"]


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


def test_the_command_checks_a_clean_pilot(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = pilot_store(tmp_path, CLEAN, FillLeft())
    facts = tmp_path / "kept.sqlite"

    main(
        [
            "bench-pilot-check",
            "--wire",
            str(store.root),
            "--site",
            PLASMO,
            "--facts",
            str(facts),
        ]
    )

    printed = capsys.readouterr().out.splitlines()
    assert printed[-1] == "pilot clean"
    assert "step_ids equal 4" in printed
    assert facts.is_file()


def test_the_command_exits_non_zero_on_leftovers(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    store = pilot_store(tmp_path, CLEAN, FillLeft(remaining=["strategies/5003"]))

    with pytest.raises(SystemExit) as stopped:
        main(["bench-pilot-check", "--wire", str(store.root), "--site", PLASMO])

    assert stopped.value.code == 1
    printed = capsys.readouterr().out.splitlines()
    assert printed[-1] == "pilot not clean: the fill left 1 on the account"
