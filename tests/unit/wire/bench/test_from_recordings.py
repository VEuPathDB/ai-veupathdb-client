from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from pyroaring import FrozenBitMap
from tests.unit.wire.bench._wire import (
    BOOLEAN,
    GO,
    GO_VALUES,
    PLASMO,
    REPRESENTATIVE,
    SERVICE,
    SIGNALP,
    SIGNALP_VALUES,
    TM,
    TM_VALUES,
    TOXO,
    TREE,
    USER,
    WHOLE,
    Recorder,
    combine_cassette,
    report,
    transcripts,
)

from veupathdb.testing.wire import Exchange, WireStore
from veupathdb.testing.wire.bench.facts import FactStore, Leaf, Missing
from veupathdb.testing.wire.bench.from_recordings import (
    StepReport,
    facts_from_wire,
    recorded_reports,
    search_definitions,
)
from veupathdb.testing.wire.bench.leaf_key import leaf_key
from veupathdb.testing.wire.bench.records import Counts
from veupathdb.testing.wire.bench.tree import (
    CombineNode,
    LeafNode,
    Node,
    OrthologNode,
    ThresholdNode,
)
from veupathdb.testing.wire.bench.wdk_bodies import threshold_node


def _facts(tmp_path: Path, store: WireStore, host: str = PLASMO) -> FactStore:
    out = tmp_path / "facts.sqlite"
    facts_from_wire(store, host, out)
    return FactStore.open(out)


@pytest.fixture
def store(tmp_path: Path) -> WireStore:
    return WireStore(tmp_path / "wire")


def _whole_step_read(wire: Recorder, records: list[tuple[str, str]]) -> Exchange:
    wire.searched(SIGNALP)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    return wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE},
        report(records, 117, 116),
    )


def test_a_count_read_makes_a_count_only_leaf(tmp_path: Path, store: WireStore) -> None:
    wire = Recorder(store)
    read = wire.add(
        "POST",
        f"{SERVICE}/record-types/transcript/searches/{SIGNALP}/reports/standard",
        {
            "searchConfig": {"parameters": SIGNALP_VALUES},
            "reportConfig": {"pagination": {"offset": 0, "numRecords": 0}},
        },
        report([], 442, 440),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES)) == Leaf(
            search=SIGNALP,
            parameters=SIGNALP_VALUES,
            status=200,
            counts=Counts(total=442, display=440),
            bits=None,
            order=None,
            ms=12.0,
        )
        assert facts.keyed(read.key()) == read.response


def test_a_whole_step_read_makes_a_leaf_with_bits(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    read = _whole_step_read(wire, transcripts(116, 1))
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        assert leaf is not None
        assert leaf.counts == Counts(total=117, display=116)
        assert leaf.bits is not None
        assert facts.index.counts(leaf.bits) == Counts(total=117, display=116)
        assert leaf.order == list(range(117))
        assert facts.index.record(116).transcript == "PF3D7_0000000.2"
        assert facts.keyed(read.key()) == read.response


def test_a_representative_read_of_a_multi_transcript_step_makes_no_bits(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE, "viewFilters": REPRESENTATIVE},
        report(transcripts(116, 0), 117, 116),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        assert leaf is not None
        assert leaf.counts == Counts(total=117, display=116)
        assert leaf.bits is None
        assert leaf.order is None
        assert facts.index.index_of("PF3D7_0000115.1") == 115
        assert facts.index.index_of("PF3D7_0000000.2") is None


def test_a_representative_read_with_one_transcript_per_gene_makes_bits(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE, "viewFilters": REPRESENTATIVE},
        report(transcripts(3, 0), 3, 3),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        assert leaf is not None
        assert leaf.bits is not None
        assert list(leaf.bits) == [0, 1, 2]


def test_a_partial_step_read_makes_no_bits(tmp_path: Path, store: WireStore) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": {"pagination": {"offset": 0, "numRecords": 1}}},
        report(transcripts(1, 0), 117, 116),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        assert leaf is not None
        assert leaf.counts == Counts(total=117, display=116)
        assert leaf.bits is None


def test_a_later_count_read_keeps_the_bits_already_read(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _whole_step_read(wire, transcripts(116, 1))
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": {"pagination": {"offset": 0, "numRecords": 0}}},
        report([], 117, 116),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        assert leaf is not None
        assert leaf.bits is not None
        assert len(leaf.bits) == 117


def test_two_reads_that_disagree_on_a_count_are_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _whole_step_read(wire, transcripts(116, 1))
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": {"pagination": {"offset": 0, "numRecords": 0}}},
        report([], 118, 116),
    )
    wire.cassette()

    with pytest.raises(ValueError, match="counts"):
        facts_from_wire(store, PLASMO, tmp_path / "facts.sqlite")


def test_a_read_after_a_parameter_edit_keys_the_new_values(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(GO)
    wire.step(9, GO, GO_VALUES)
    edited = {**GO_VALUES, "go_typeahead": '["GO:0044217"]'}
    wire.add(
        "PUT",
        f"{USER}/steps/9/search-config",
        {"parameters": edited, "filters": [], "wdkWeight": 0},
        status=204,
    )
    wire.add(
        "POST",
        f"{USER}/steps/9/reports/standard",
        {"reportConfig": {"pagination": {"offset": 0, "numRecords": 0}}},
        report([], 9, 9),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", GO, GO_VALUES)) is None
        edited_leaf = facts.leaf(leaf_key("transcript", GO, edited))
        assert edited_leaf is not None
        assert edited_leaf.counts == Counts(total=9, display=9)


def test_a_combined_step_read_makes_no_leaf_but_feeds_the_index(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.step(
        3,
        BOOLEAN,
        {
            "bq_left_op_TranscriptRecordClasses_TranscriptRecordClass": "",
            "bq_right_op_TranscriptRecordClasses_TranscriptRecordClass": "",
            "bq_operator": "INTERSECT",
        },
    )
    wire.add(
        "POST",
        f"{USER}/steps/3/reports/standard",
        {"reportConfig": WHOLE},
        report(transcripts(2, 0), 2, 2),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.index.index_of("PF3D7_0000001.1") == 1
        assert facts.leaf(leaf_key("transcript", BOOLEAN, {})) is None


def _orthologs_read(wire: Recorder, rows: list[dict[str, str]]) -> Exchange:
    return wire.add(
        "POST",
        "/toxo.qa/service/record-types/gene/records",
        {
            "primaryKey": [
                {"name": "source_id", "value": "TGME49_208030"},
                {"name": "project_id", "value": "ToxoDB"},
            ],
            "attributes": ["organism"],
            "tables": ["Orthologs"],
        },
        {
            "id": [
                {"name": "source_id", "value": "TGME49_208030"},
                {"name": "project_id", "value": "ToxoDB"},
            ],
            "attributes": {"organism": "Toxoplasma gondii ME49"},
            "tables": {"Orthologs": rows},
            "tableErrors": [],
            "displayName": "TGME49_208030",
            "recordClassName": "GeneRecordClasses.GeneRecordClass",
        },
    )


def test_an_orthologs_table_read_is_not_a_fact(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store, TOXO)
    read = _orthologs_read(
        wire,
        [
            {
                "organism": "Neospora caninum Liverpool",
                "ortho_source_id": "NCLIV_010730-t26_1",
                "ortho_gene_source_id": "NCLIV_010730",
                "is_syntenic": "no",
                "source_id": "TGME49_208030",
            }
        ],
    )
    wire.cassette()

    with _facts(tmp_path, store, TOXO) as facts:
        assert facts.keyed(read.key()) is None
        assert facts.index.index_of("NCLIV_010730-t26_1") is None


def test_another_site_is_ignored(tmp_path: Path, store: WireStore) -> None:
    wire = Recorder(store, TOXO)
    read = _whole_step_read(wire, transcripts(116, 1))
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES)) is None
        assert facts.keyed(read.key()) is None
        assert facts.index.index_of("PF3D7_0000000.1") is None


SIGNALP_LEAF = LeafNode(key=leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
GO_LEAF = LeafNode(key=leaf_key("transcript", GO, GO_VALUES))
COUNT_READ = {"reportConfig": {"pagination": {"offset": 0, "numRecords": 0}}}


def _reports(store: WireStore, wire: Recorder, *steps: int) -> list[StepReport]:
    for step in steps:
        wire.add(
            "POST",
            f"{USER}/steps/{step}/reports/standard",
            COUNT_READ,
            report([], 1, 1),
        )
    cassette = wire.cassette()
    return recorded_reports(store, cassette, PLASMO, search_definitions(store, PLASMO))


def _trees(store: WireStore, wire: Recorder, *steps: int) -> list[Node | Missing]:
    return [one.tree for one in _reports(store, wire, *steps)]


def test_a_strategy_tree_makes_a_combine_node(store: WireStore) -> None:
    wire = combine_cassette(store, "MINUS")
    wire.add("POST", f"{USER}/strategies", TREE, {"id": 50})

    assert _trees(store, wire, 1, 2, 3) == [
        SIGNALP_LEAF,
        GO_LEAF,
        CombineNode(op="MINUS", left=SIGNALP_LEAF, right=GO_LEAF),
    ]


def test_a_left_only_combine_is_read(store: WireStore) -> None:
    wire = combine_cassette(store, "LONLY")
    wire.add("POST", f"{USER}/strategies", TREE, {"id": 50})

    assert _trees(store, wire, 3) == [
        CombineNode(op="LONLY", left=SIGNALP_LEAF, right=GO_LEAF)
    ]


def test_an_operator_wdk_parses_by_another_spelling_is_refused(
    store: WireStore,
) -> None:
    wire = combine_cassette(store, "and")
    wire.add("POST", f"{USER}/strategies", TREE, {"id": 50})

    with pytest.raises(ValueError, match="bq_operator"):
        _trees(store, wire, 3)


def test_a_step_tree_write_makes_an_ortholog_node(store: WireStore) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    wire.step(
        4,
        "GenesByOrthologs",
        {
            "organism": '["Plasmodium vivax P01","Plasmodium knowlesi strain H"]',
            "isSyntenic": "yes",
            "gene_result": "",
        },
    )
    wire.add(
        "PUT",
        f"{USER}/strategies/50/step-tree",
        {"stepTree": {"stepId": 4, "primaryInput": {"stepId": 1}}},
        status=204,
    )

    assert _trees(store, wire, 4) == [
        OrthologNode(
            input=SIGNALP_LEAF,
            organisms=frozenset(
                {"Plasmodium vivax P01", "Plasmodium knowlesi strain H"}
            ),
            syntenic=True,
        )
    ]


def test_a_combine_whose_inputs_are_never_set_is_missing(store: WireStore) -> None:
    wire = combine_cassette(store, "UNION")

    assert _trees(store, wire, 1, 2, 3) == [
        SIGNALP_LEAF,
        GO_LEAF,
        Missing(what="inputs of step 3 are not set"),
    ]


def test_an_edited_step_and_the_tree_over_it_are_missing(store: WireStore) -> None:
    wire = combine_cassette(store, "UNION")
    wire.add("PATCH", f"{USER}/strategies/50", TREE, status=204)
    wire.add(
        "PUT",
        f"{USER}/steps/2/search-config",
        {"parameters": {**GO_VALUES, "go_typeahead": '["GO:0044217"]'}},
        status=204,
    )

    assert _trees(store, wire, 1, 2, 3) == [
        SIGNALP_LEAF,
        Missing(what="step 2 edited in the cassette"),
        Missing(what="step 2 edited in the cassette"),
    ]


def test_a_step_whose_inputs_change_is_missing(store: WireStore) -> None:
    wire = combine_cassette(store, "UNION")
    for primary, secondary in ((1, 2), (2, 1)):
        wire.add(
            "PUT",
            f"{USER}/strategies/50/step-tree",
            {
                "stepTree": {
                    "stepId": 3,
                    "primaryInput": {"stepId": primary},
                    "secondaryInput": {"stepId": secondary},
                }
            },
            status=204,
        )

    assert _trees(store, wire, 3) == [Missing(what="step 3 edited in the cassette")]


def test_reports_on_another_site_are_ignored(store: WireStore) -> None:
    wire = Recorder(store, TOXO)
    wire.searched(SIGNALP)
    wire.step(1, SIGNALP, SIGNALP_VALUES)

    assert _reports(store, wire, 1) == []


SPAN = "GenesBySpanLogic"


def _span_definition(wire: Recorder) -> None:
    wire.add(
        "GET",
        f"{SERVICE}/record-types/transcript/searches/{SPAN}",
        response={
            "searchData": {
                "urlSegment": SPAN,
                "parameters": [
                    {"name": "span_a", "type": "input-step"},
                    {"name": "span_b", "type": "input-step"},
                    {"name": "span_operation", "type": "single-pick-vocabulary"},
                ],
            }
        },
    )


SPAN_VALUES = {"span_a": "", "span_b": "", "span_operation": "overlap"}


def test_a_step_of_a_search_with_an_input_step_is_an_unknown_transform(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _span_definition(wire)
    wire.step(5, SPAN, SPAN_VALUES)

    reports = _reports(store, wire, 5)
    assert [(one.kind, one.tree) for one in reports] == [
        ("transform", Missing(what=f"transform search {SPAN}"))
    ]
    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", SPAN, SPAN_VALUES)) is None


def test_a_step_fed_by_another_step_is_an_unknown_transform(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.searched(SPAN)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    wire.step(5, SPAN, SPAN_VALUES)
    wire.add(
        "PUT",
        f"{USER}/strategies/50/step-tree",
        {"stepTree": {"stepId": 5, "primaryInput": {"stepId": 1}}},
        status=204,
    )

    reports = _reports(store, wire, 5)
    assert [(one.kind, one.tree) for one in reports] == [
        ("transform", Missing(what=f"transform search {SPAN}"))
    ]
    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", SPAN, SPAN_VALUES)) is None


def test_a_boolean_of_another_record_class_is_an_unknown_transform(
    store: WireStore,
) -> None:
    gene_boolean = "boolean_question_GeneRecordClasses_GeneRecordClass"
    wire = Recorder(store)
    wire.step(6, gene_boolean, {"bq_operator": "UNION"})

    reports = _reports(store, wire, 6)
    assert [(one.kind, one.tree) for one in reports] == [
        ("transform", Missing(what=f"transform search {gene_boolean}"))
    ]


def test_a_sorted_whole_read_keeps_bits_but_no_order(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {
            "reportConfig": {
                **WHOLE,
                "sorting": [{"attributeName": "gene_product", "direction": "ASC"}],
            }
        },
        report(transcripts(3, 0), 3, 3),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        assert leaf is not None
        assert leaf.bits == FrozenBitMap([0, 1, 2])
        assert leaf.order is None


def test_a_representative_read_of_the_whole_view_makes_no_bits(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE, "viewFilters": REPRESENTATIVE},
        report(transcripts(116, 1), 117, 116, view=116),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        assert leaf is not None
        assert leaf.counts == Counts(total=117, display=116)
        assert leaf.bits is None


DEFAULT_FILTER = {
    "name": "matched_transcript_filter_array",
    "value": {"values": ["Y"]},
    "disabled": False,
}


@pytest.mark.parametrize(
    "config",
    [
        {"filters": [{"name": "gene_boolean_filter_array", "value": {}}]},
        {"filters": [{**DEFAULT_FILTER, "value": {"values": ["N"]}}]},
        {"filters": [{**DEFAULT_FILTER, "value": {"values": ["Y", "N"]}}]},
        {"filters": [{**DEFAULT_FILTER, "disabled": True}]},
        {"wdkWeight": 10},
        {"columnFilters": {"gene_product": {"value": "kinase"}}},
    ],
)
def test_a_step_created_with_a_filter_or_weight_is_refused(
    tmp_path: Path, store: WireStore, config: dict[str, object]
) -> None:
    wire = Recorder(store)
    wire.add(
        "POST",
        f"{USER}/steps",
        {
            "searchName": SIGNALP,
            "searchConfig": {"parameters": SIGNALP_VALUES, **config},
        },
        {"id": 7},
    )
    wire.cassette()

    with pytest.raises(ValueError, match="search config sends"):
        facts_from_wire(store, PLASMO, tmp_path / "facts.sqlite")


def test_a_search_report_with_a_filter_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.add(
        "POST",
        f"{SERVICE}/record-types/transcript/searches/{SIGNALP}/reports/standard",
        {
            "searchConfig": {
                "parameters": SIGNALP_VALUES,
                "filters": [{"name": "gene_boolean_filter_array", "value": {}}],
            },
            "reportConfig": {"pagination": {"offset": 0, "numRecords": 0}},
        },
        report([], 442, 440),
    )
    wire.cassette()

    with pytest.raises(ValueError, match="search config sends filters"):
        facts_from_wire(store, PLASMO, tmp_path / "facts.sqlite")


def test_an_edit_that_sends_a_weight_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.step(9, GO, GO_VALUES)
    wire.add(
        "PUT",
        f"{USER}/steps/9/search-config",
        {"parameters": GO_VALUES, "wdkWeight": 5},
        status=204,
    )
    wire.cassette()

    with pytest.raises(ValueError, match="search config sends weight"):
        facts_from_wire(store, PLASMO, tmp_path / "facts.sqlite")


def test_the_default_transcript_filter_alone_is_accepted(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(GO)
    wire.step(9, GO, GO_VALUES)
    wire.add(
        "PUT",
        f"{USER}/steps/9/search-config",
        {
            "parameters": GO_VALUES,
            "filters": [DEFAULT_FILTER],
            "columnFilters": {},
            "wdkWeight": 0,
        },
        status=204,
    )
    wire.add(
        "POST",
        f"{USER}/steps/9/reports/standard",
        {"reportConfig": {"pagination": {"offset": 0, "numRecords": 0}}},
        report([], 9, 9),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", GO, GO_VALUES)) is not None


def test_two_whole_reads_with_other_ids_are_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _whole_step_read(wire, transcripts(116, 1))
    other = [("PF3D7_9999999", "PF3D7_9999999.1"), *transcripts(115, 1)]
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE},
        report(other, 117, 116),
    )
    wire.cassette()

    with pytest.raises(ValueError, match="records"):
        facts_from_wire(store, PLASMO, tmp_path / "facts.sqlite")


def test_a_step_read_before_its_search_path_still_makes_a_leaf(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE},
        report(transcripts(3, 0), 3, 3),
    )
    wire.searched(SIGNALP)
    cassette = wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.leaf(SIGNALP_LEAF.key) is not None
    definitions = search_definitions(store, PLASMO)
    assert [
        one.tree for one in recorded_reports(store, cassette, PLASMO, definitions)
    ] == [SIGNALP_LEAF]


def test_a_step_sent_the_default_filter_shares_the_unfiltered_leaf(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.add(
        "POST",
        f"{USER}/steps",
        {
            "searchName": SIGNALP,
            "searchConfig": {"parameters": SIGNALP_VALUES, "filters": [DEFAULT_FILTER]},
        },
        {"id": 7},
    )
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE},
        report(transcripts(3, 0), 3, 3),
    )
    wire.add(
        "POST",
        f"{SERVICE}/record-types/transcript/searches/{SIGNALP}/reports/standard",
        {
            "searchConfig": {"parameters": SIGNALP_VALUES},
            "reportConfig": {"pagination": {"offset": 0, "numRecords": 0}},
        },
        report([], 3, 3),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        assert leaf is not None
        assert leaf.bits == FrozenBitMap([0, 1, 2])
        assert leaf.counts == Counts(total=3, display=3)


def test_a_transform_defined_in_another_cassette_is_a_transform(
    tmp_path: Path, store: WireStore
) -> None:
    defining = Recorder(store)
    _span_definition(defining)
    defining.cassette("t/defining")
    wire = Recorder(store)
    wire.step(5, SPAN, SPAN_VALUES)

    reports = _reports(store, wire, 5)
    assert [(one.kind, one.tree) for one in reports] == [
        ("transform", Missing(what=f"transform search {SPAN}"))
    ]
    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", SPAN, SPAN_VALUES)) is None


def test_a_record_type_read_in_another_cassette_keys_the_leaf(
    tmp_path: Path, store: WireStore
) -> None:
    defining = Recorder(store)
    defining.searched(SIGNALP)
    defining.cassette("t/defining")
    wire = Recorder(store)
    wire.step(7, SIGNALP, SIGNALP_VALUES)
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE},
        report(transcripts(3, 0), 3, 3),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(SIGNALP_LEAF.key)
        assert leaf is not None
        assert leaf.bits == FrozenBitMap([0, 1, 2])


PF = "Plasmodium falciparum 3D7"


def test_a_recorded_transmembrane_leaf_is_a_threshold(store: WireStore) -> None:
    wire = Recorder(store)
    wire.searched(TM)
    wire.step(2, TM, TM_VALUES)

    assert _trees(store, wire, 2) == [
        ThresholdNode(
            search=TM,
            organisms=frozenset({PF}),
            column="tm_count",
            low=Decimal(2),
            high=Decimal(99),
        )
    ]


EXONS = "GenesByExonCount"


@pytest.mark.parametrize(
    ("scope", "column"), [("Transcript", "exon_count"), ("Gene", "gene_exon_count")]
)
def test_an_exon_count_leaf_reads_the_column_of_its_scope(
    scope: str, column: str
) -> None:
    parameters = {
        "organism": f'["{PF}", "Plasmodium vivax P01"]',
        "scope": scope,
        "num_exons_gte": "2",
        "num_exons_lte": "3.5",
    }
    assert threshold_node(EXONS, parameters) == ThresholdNode.model_validate(
        {
            "search": EXONS,
            "organisms": [PF, "Plasmodium vivax P01"],
            "column": column,
            "low": "2",
            "high": "3.5",
        }
    )


def test_another_search_is_no_threshold() -> None:
    assert threshold_node(SIGNALP, SIGNALP_VALUES) is None
    assert threshold_node(GO, GO_VALUES) is None


@pytest.mark.parametrize(
    "parameters",
    [
        {**TM_VALUES, "min_tm": "two"},
        {"organism": TM_VALUES["organism"], "max_tm": "99"},
        {**TM_VALUES, "weight": "1"},
    ],
)
def test_a_threshold_leaf_with_other_parameters_is_refused(
    parameters: dict[str, str],
) -> None:
    with pytest.raises(ValidationError):
        threshold_node(TM, parameters)


def _read_back(wire: Recorder, step: int, parameters: dict[str, str]) -> None:
    wire.add(
        "GET",
        f"{USER}/steps/{step}",
        response={
            "id": step,
            "searchName": GO,
            "searchConfig": {"parameters": parameters},
        },
    )


def test_a_step_read_learns_how_wdk_returns_each_sent_value(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(GO)
    wire.step(1, GO, GO_VALUES)
    _read_back(wire, 1, {**GO_VALUES, "go_term_evidence": '["Curated","Computed"]'})
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        evidence = facts.parameter_value(
            GO, "go_term_evidence", GO_VALUES["go_term_evidence"]
        )
        slim = facts.parameter_value(GO, "go_term_slim", "No")
        unseen = facts.parameter_value(GO, "go_term_slim", "Yes")

    assert (evidence, slim, unseen) == ('["Curated","Computed"]', "No", None)


def test_a_strategy_read_learns_values_and_skips_step_inputs(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(BOOLEAN)
    sent = {
        "bq_left_op_TranscriptRecordClasses_TranscriptRecordClass": "",
        "bq_operator": "UNION",
    }
    wire.step(3, BOOLEAN, sent)
    read = {
        "bq_left_op_TranscriptRecordClasses_TranscriptRecordClass": "1",
        "bq_operator": "UNION",
    }
    wire.add(
        "GET",
        f"{USER}/strategies/9",
        response={
            "steps": {
                "3": {
                    "id": 3,
                    "searchName": BOOLEAN,
                    "searchConfig": {"parameters": read},
                }
            }
        },
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        operator = facts.parameter_value(BOOLEAN, "bq_operator", "UNION")
        left = facts.parameter_value(
            BOOLEAN, "bq_left_op_TranscriptRecordClasses_TranscriptRecordClass", ""
        )

    assert (operator, left) == ("UNION", None)


def test_two_reads_of_one_sent_value_that_disagree_are_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(GO)
    wire.step(1, GO, GO_VALUES)
    _read_back(wire, 1, {**GO_VALUES, "go_term_slim": "no"})
    wire.step(2, GO, GO_VALUES)
    _read_back(wire, 2, {**GO_VALUES, "go_term_slim": "NO"})
    wire.cassette()

    with pytest.raises(ValueError, match="go_term_slim"):
        _facts(tmp_path, store)
