from pathlib import Path

import pytest
from tests.unit.wire.bench._wire import (
    GO,
    GO_VALUES,
    PLASMO,
    REPRESENTATIVE,
    SERVICE,
    SIGNALP,
    SIGNALP_VALUES,
    TM,
    TM_VALUES,
    TREE,
    USER,
    WHOLE,
    Recorder,
    combine_cassette,
    report,
    transcripts,
)

from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.bench.facts import (
    FactStore,
    OrthologRead,
    Relation,
    UniverseRecord,
)
from veupathdb.testing.wire.bench.from_recordings import facts_from_wire
from veupathdb.testing.wire.bench.leaf_key import leaf_key
from veupathdb.testing.wire.bench.records import RecordId
from veupathdb.testing.wire.bench.reproduce import Verdict, reproduce, summary

CASSETTE = "t/one"
COUNT_ONLY = {"pagination": {"offset": 0, "numRecords": 0}}
LEFT = transcripts(4, 1)
RIGHT = [("PF3D7_0000000", "PF3D7_0000000.2")] + [
    (f"PF3D7_{i:07d}", f"PF3D7_{i:07d}.1") for i in range(2, 6)
]
BOTH = [
    ("PF3D7_0000000", "PF3D7_0000000.2"),
    ("PF3D7_0000002", "PF3D7_0000002.1"),
    ("PF3D7_0000003", "PF3D7_0000003.1"),
]
ORTHOLOGS = {
    "organism": '["Plasmodium vivax P01"]',
    "isSyntenic": "no",
    "gene_result": "",
}


@pytest.fixture
def store(tmp_path: Path) -> WireStore:
    return WireStore(tmp_path / "wire")


def _verdicts(tmp_path: Path, store: WireStore) -> list[Verdict]:
    out = tmp_path / "facts.sqlite"
    facts_from_wire([store], PLASMO, out)
    with FactStore.open(out) as facts:
        return reproduce(store, PLASMO, facts)


def _read(
    wire: Recorder,
    step: int,
    records: list[tuple[str, str]],
    total: int,
    display: int,
    config: object = WHOLE,
) -> None:
    wire.add(
        "POST",
        f"{USER}/steps/{step}/reports/standard",
        {"reportConfig": config},
        report(records, total, display),
    )


def _intersect(store: WireStore, whole: bool = True) -> Recorder:
    wire = combine_cassette(store, "INTERSECT")
    wire.add("POST", f"{USER}/strategies", TREE, {"id": 50})
    _read(wire, 1, LEFT, 5, 4)
    if whole:
        _read(wire, 2, RIGHT, 5, 5)
    else:
        _read(wire, 2, [], 5, 5, COUNT_ONLY)
    return wire


def _verdict(
    seq: int, kind: str, outcome: str, detail: str, cassette: str = CASSETTE
) -> Verdict:
    return Verdict.model_validate(
        {
            "cassette": cassette,
            "seq": seq,
            "kind": kind,
            "outcome": outcome,
            "detail": detail,
        }
    )


def test_a_whole_read_whose_ids_disagree_with_its_count_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    _read(wire, 7, transcripts(1, 1), 2, 2)
    wire.cassette()

    with pytest.raises(ValueError, match="records total=2 display=1"):
        facts_from_wire([store], PLASMO, tmp_path / "facts.sqlite")


def test_a_combine_of_two_whole_leaves_reproduces(
    tmp_path: Path, store: WireStore
) -> None:
    wire = _intersect(store)
    _read(wire, 3, BOTH, 3, 3)
    wire.cassette()

    assert _verdicts(tmp_path, store) == [
        _verdict(6, "leaf_count", "equal", "transcripts 5, genes 4"),
        _verdict(7, "leaf_count", "equal", "transcripts 5, genes 5"),
        _verdict(8, "step_count", "equal", "transcripts 3, genes 3"),
        _verdict(8, "step_ids", "equal", "3 transcripts"),
    ]


def test_a_combine_over_a_count_only_leaf_is_outside(
    tmp_path: Path, store: WireStore
) -> None:
    wire = _intersect(store, whole=False)
    _read(wire, 3, BOTH, 3, 3)
    wire.cassette()

    go = leaf_key("transcript", GO, GO_VALUES)
    assert _verdicts(tmp_path, store) == [
        _verdict(6, "leaf_count", "equal", "transcripts 5, genes 4"),
        _verdict(7, "leaf_count", "outside", f"ids of leaf {go}"),
        _verdict(8, "step_count", "outside", f"bits of leaf {go}"),
        _verdict(8, "step_ids", "outside", f"bits of leaf {go}"),
    ]


def test_a_wrong_recorded_count_differs(tmp_path: Path, store: WireStore) -> None:
    wire = _intersect(store)
    _read(wire, 3, BOTH, 4, 3)
    wire.cassette()

    assert _verdicts(tmp_path, store) == [
        _verdict(6, "leaf_count", "equal", "transcripts 5, genes 4"),
        _verdict(7, "leaf_count", "equal", "transcripts 5, genes 5"),
        _verdict(
            8,
            "step_count",
            "differs",
            "recorded transcripts 4, genes 3; evaluated transcripts 3, genes 3",
        ),
        _verdict(8, "page", "equal", "page of 3 at offset 0"),
    ]


def test_a_whole_read_with_other_ids_differs(tmp_path: Path, store: WireStore) -> None:
    wire = _intersect(store)
    _read(wire, 3, [("PF3D7_0000000", "PF3D7_0000000.1"), *BOTH[1:]], 3, 3)
    wire.cassette()

    assert _verdicts(tmp_path, store) == [
        _verdict(6, "leaf_count", "equal", "transcripts 5, genes 4"),
        _verdict(7, "leaf_count", "equal", "transcripts 5, genes 5"),
        _verdict(8, "step_count", "equal", "transcripts 3, genes 3"),
        _verdict(
            8,
            "step_ids",
            "differs",
            "1 recorded transcripts not evaluated, 1 evaluated transcripts not recorded",
        ),
    ]


def test_a_partial_read_of_a_combine_gets_a_count_and_a_page_verdict(
    tmp_path: Path, store: WireStore
) -> None:
    wire = _intersect(store)
    _read(wire, 3, BOTH[:1], 3, 3, {"pagination": {"offset": 0, "numRecords": 1}})
    wire.cassette()

    assert _verdicts(tmp_path, store) == [
        _verdict(6, "leaf_count", "equal", "transcripts 5, genes 4"),
        _verdict(7, "leaf_count", "equal", "transcripts 5, genes 5"),
        _verdict(8, "step_count", "equal", "transcripts 3, genes 3"),
        _verdict(8, "page", "equal", "page of 1 at offset 0"),
    ]


def test_a_report_on_an_edited_step_is_outside(
    tmp_path: Path, store: WireStore
) -> None:
    wire = _intersect(store)
    wire.add(
        "PUT",
        f"{USER}/steps/2/search-config",
        {"parameters": {**GO_VALUES, "go_typeahead": '["GO:0044217"]'}},
        status=204,
    )
    _read(wire, 2, [], 4, 4, COUNT_ONLY)
    _read(wire, 3, [], 2, 2, COUNT_ONLY)
    wire.cassette()

    assert _verdicts(tmp_path, store) == [
        _verdict(6, "leaf_count", "equal", "transcripts 5, genes 4"),
        _verdict(7, "leaf_count", "outside", "step 2 edited in the cassette"),
        _verdict(9, "leaf_count", "outside", "step 2 edited in the cassette"),
        _verdict(10, "step_count", "outside", "step 2 edited in the cassette"),
    ]


def test_a_report_on_a_step_not_created_in_the_cassette_is_outside(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _read(wire, 4, [], 7, 7, COUNT_ONLY)
    wire.cassette()

    assert _verdicts(tmp_path, store) == [
        _verdict(0, "step_count", "outside", "uncreated step 4")
    ]


def test_a_combine_whose_inputs_are_never_set_is_outside(
    tmp_path: Path, store: WireStore
) -> None:
    wire = combine_cassette(store, "UNION")
    _read(wire, 3, [], 7, 7, COUNT_ONLY)
    wire.cassette()

    assert _verdicts(tmp_path, store) == [
        _verdict(5, "step_count", "outside", "inputs of step 3 are not set")
    ]


VIVAX = [("PVP01_0000000", "PVP01_0000000.1")]


def _orthologs(store: WireStore) -> Recorder:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    wire.step(4, "GenesByOrthologs", ORTHOLOGS)
    wire.add(
        "PUT",
        f"{USER}/strategies/50/step-tree",
        {"stepTree": {"stepId": 4, "primaryInput": {"stepId": 1}}},
        status=204,
    )
    _read(wire, 1, transcripts(1, 0), 1, 1)
    return wire


def test_an_orthologs_step_is_outside_without_organisms(
    tmp_path: Path, store: WireStore
) -> None:
    wire = _orthologs(store)
    _read(wire, 4, VIVAX, 1, 1)
    wire.cassette()

    missing = "organism of transcript PF3D7_0000000.1"
    assert _verdicts(tmp_path, store) == [
        _verdict(4, "leaf_count", "equal", "transcripts 1, genes 1"),
        _verdict(5, "orthologs", "outside", missing),
        _verdict(5, "step_ids", "outside", missing),
    ]


def test_an_orthologs_step_reproduces_over_a_read_pair(
    tmp_path: Path, store: WireStore
) -> None:
    wire = _orthologs(store)
    _read(wire, 4, VIVAX, 1, 1)
    wire.cassette()
    out = tmp_path / "facts.sqlite"
    facts_from_wire([store], PLASMO, out)

    with FactStore.open(out) as facts:
        facts.put_universe(
            ["Plasmodium falciparum 3D7"],
            [
                UniverseRecord(
                    id=facts.index.record(0), organism="Plasmodium falciparum 3D7"
                )
            ],
        )
        facts.put_relations(
            OrthologRead(
                source="Plasmodium falciparum 3D7",
                target="Plasmodium vivax P01",
                syntenic=False,
            ),
            [Relation(gene="PF3D7_0000000", target=1)],
        )
        assert reproduce(store, PLASMO, facts) == [
            _verdict(4, "leaf_count", "equal", "transcripts 1, genes 1"),
            _verdict(5, "orthologs", "equal", "transcripts 1, genes 1"),
            _verdict(5, "step_ids", "equal", "1 transcripts"),
        ]


def test_a_failed_report_is_outside(tmp_path: Path, store: WireStore) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    wire.add(
        "POST",
        f"{USER}/steps/1/reports/standard",
        {"reportConfig": COUNT_ONLY},
        {"status": "server_error"},
        status=500,
    )
    wire.cassette()

    assert _verdicts(tmp_path, store) == [
        _verdict(2, "leaf_count", "outside", "report answered status 500")
    ]


def test_the_summary_counts_outcomes_and_groups_outside_reasons() -> None:
    verdicts = [
        _verdict(1, "leaf_count", "equal", "transcripts 1, genes 1"),
        _verdict(2, "step_count", "outside", "step 2 edited in the cassette"),
        _verdict(3, "step_count", "outside", "step 5 edited in the cassette"),
        _verdict(4, "step_count", "outside", "uncreated step 9"),
        _verdict(5, "orthologs", "outside", f"bits of leaf {'a' * 64}"),
    ]

    assert summary(verdicts) == [
        "leaf_count equal 1",
        "orthologs outside 1",
        "step_count outside 3",
        "outside step_count 2 step <n> edited in the cassette",
        "outside step_count 1 uncreated step <n>",
        "outside orthologs 1 bits of leaf <key>",
        "outside 1 step 2 edited in the cassette",
        "outside 1 step 5 edited in the cassette",
        "outside 1 uncreated step 9",
        f"outside 1 bits of leaf {'a' * 64}",
    ]


def _threshold_read(store: WireStore) -> None:
    wire = Recorder(store)
    wire.searched(TM)
    wire.step(2, TM, TM_VALUES)
    _read(wire, 2, [("PF3D7_0000001", "PF3D7_0000001.1")], 1, 1)
    wire.cassette()


def test_a_threshold_leaf_is_outside_without_its_universe(
    tmp_path: Path, store: WireStore
) -> None:
    _threshold_read(store)

    missing = "record universe of Plasmodium falciparum 3D7"
    assert _verdicts(tmp_path, store) == [
        _verdict(2, "leaf_count", "outside", missing),
        _verdict(2, "step_ids", "outside", missing),
    ]


def test_a_threshold_leaf_reproduces_from_stored_columns(
    tmp_path: Path, store: WireStore
) -> None:
    _threshold_read(store)
    out = tmp_path / "facts.sqlite"
    facts_from_wire([store], PLASMO, out)

    with FactStore.open(out) as facts:
        facts.put_universe(
            ["Plasmodium falciparum 3D7"],
            [
                UniverseRecord(
                    id=RecordId(gene=gene, transcript=f"{gene}.1", project="PlasmoDB"),
                    organism="Plasmodium falciparum 3D7",
                    attributes={"tm_count": tm},
                )
                for gene, tm in (
                    ("PF3D7_0000001", "3"),
                    ("PF3D7_0000000", "1"),
                    ("PF3D7_0000002", None),
                )
            ],
        )
        assert reproduce(store, PLASMO, facts) == [
            _verdict(2, "leaf_count", "equal", "transcripts 1, genes 1"),
            _verdict(2, "step_ids", "equal", "1 transcripts"),
        ]


def _paged_leaf(store: WireStore, page: list[tuple[str, str]], config: object) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    _read(wire, 1, LEFT, 5, 4)
    _read(wire, 1, page, 5, 4, config)
    wire.cassette()


PAGE = {"attributes": ["primary_key"], "pagination": {"offset": 1, "numRecords": 2}}


def test_a_page_of_a_leaf_is_its_order_sliced(tmp_path: Path, store: WireStore) -> None:
    _paged_leaf(store, LEFT[1:3], PAGE)

    assert _verdicts(tmp_path, store)[1:] == [
        _verdict(3, "leaf_count", "equal", "transcripts 5, genes 4"),
        _verdict(3, "page", "equal", "page of 2 at offset 1"),
    ]


def test_a_page_in_another_order_differs(tmp_path: Path, store: WireStore) -> None:
    _paged_leaf(store, [LEFT[2], LEFT[1]], PAGE)

    assert _verdicts(tmp_path, store)[-1] == _verdict(
        3,
        "page",
        "differs",
        "recorded page of 2 at offset 1 differs from the evaluated page of 2",
    )


def test_a_sorted_page_is_outside(tmp_path: Path, store: WireStore) -> None:
    sorted_page = {**PAGE, "sorting": [{"attributeName": "gene", "direction": "ASC"}]}
    _paged_leaf(store, LEFT[1:3], sorted_page)

    assert _verdicts(tmp_path, store)[-1] == _verdict(
        3, "page", "outside", "a report under its own sorting"
    )


def test_a_threshold_search_report_is_judged_in_ids_and_counts(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.add(
        "POST",
        f"{SERVICE}/record-types/transcript/searches/{TM}/reports/standard",
        {"searchConfig": {"parameters": TM_VALUES}, "reportConfig": WHOLE},
        report([("PF3D7_0000001", "PF3D7_0000001.1")], 1, 1),
    )
    wire.cassette()

    missing = "record universe of Plasmodium falciparum 3D7"
    assert _verdicts(tmp_path, store) == [
        _verdict(0, "leaf_count", "outside", missing),
        _verdict(0, "step_ids", "outside", missing),
    ]


def test_a_page_of_a_leaf_without_order_is_outside(
    tmp_path: Path, store: WireStore
) -> None:
    sorted_whole = {**WHOLE, "sorting": [{"attributeName": "gene", "direction": "ASC"}]}
    _paged_leaf_after(store, sorted_whole)

    verdict = _verdicts(tmp_path, store)[-1]
    assert (verdict.kind, verdict.outcome) == ("page", "outside")
    assert verdict.detail.startswith("record order of leaf ")


def test_a_page_of_a_computed_node_is_judged_in_primary_key_order(
    tmp_path: Path, store: WireStore
) -> None:
    wire = _intersect(store)
    _read(wire, 3, BOTH[1:2], 3, 3, {"pagination": {"offset": 1, "numRecords": 1}})
    wire.cassette()

    assert _verdicts(tmp_path, store)[-1] == _verdict(
        8, "page", "equal", "page of 1 at offset 1"
    )


def test_a_page_of_a_computed_node_in_another_order_differs(
    tmp_path: Path, store: WireStore
) -> None:
    wire = _intersect(store)
    _read(wire, 3, BOTH[2:], 3, 3, {"pagination": {"offset": 1, "numRecords": 1}})
    wire.cassette()

    assert _verdicts(tmp_path, store)[-1] == _verdict(
        8,
        "page",
        "differs",
        "recorded page of 1 at offset 1 differs from the evaluated page of 1",
    )


def _paged_leaf_after(store: WireStore, whole: object) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    _read(wire, 1, LEFT, 5, 4, whole)
    _read(wire, 1, LEFT[1:3], 5, 4, PAGE)
    wire.cassette()


def test_a_page_with_tables_is_outside(tmp_path: Path, store: WireStore) -> None:
    _paged_leaf(store, LEFT[1:3], {**PAGE, "tables": ["Alias"]})

    assert _verdicts(tmp_path, store)[-1] == _verdict(
        3, "page", "outside", "tables ['Alias']"
    )


def test_a_page_under_another_view_filter_is_outside(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    _read(wire, 1, LEFT, 5, 4)
    wire.add(
        "POST",
        f"{USER}/steps/1/reports/standard",
        {
            "reportConfig": PAGE,
            "viewFilters": [{"name": "gene_boolean_filter_array", "value": {"x": 1}}],
        },
        report(LEFT[1:3], 5, 4),
    )
    wire.cassette()

    assert _verdicts(tmp_path, store)[-1] == _verdict(
        3,
        "page",
        "outside",
        "view filter gene_boolean_filter_array with value {'x': 1}",
    )


def test_a_representative_page_is_outside(tmp_path: Path, store: WireStore) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    _read(wire, 1, LEFT, 5, 4)
    wire.add(
        "POST",
        f"{USER}/steps/1/reports/standard",
        {"reportConfig": PAGE, "viewFilters": REPRESENTATIVE},
        report(LEFT[1:3], 5, 4),
    )
    wire.cassette()

    assert _verdicts(tmp_path, store)[-1] == _verdict(
        3, "page", "outside", "representative transcript view of the answer"
    )
