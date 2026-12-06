import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pyroaring import FrozenBitMap

from veupathdb.testing.wire import Cassette, CassetteHeader, Exchange, WireStore
from veupathdb.testing.wire.bench.facts import FactStore, Leaf, Relation
from veupathdb.testing.wire.bench.from_recordings import (
    facts_from_wire,
    recorded_trees,
)
from veupathdb.testing.wire.bench.leaf_key import leaf_key
from veupathdb.testing.wire.bench.records import Counts
from veupathdb.testing.wire.bench.tree import CombineNode, LeafNode, OrthologNode

PLASMO = "qa.plasmodb.org"
TOXO = "qa.toxodb.org"
SERVICE = "/plasmo.qa/service"
USER = f"{SERVICE}/users/900000001"
RECORDED_AT = datetime(2026, 12, 1, 11, 30, tzinfo=UTC)
SIGNALP = "GenesWithSignalPeptide"
SIGNALP_VALUES = {
    "organism": '["Plasmodium falciparum 3D7"]',
    "signalp_version": "SignalP-6.0",
}
TM = "GenesByTransmembraneDomains"
TM_VALUES = {
    "max_tm": "99",
    "min_tm": "2",
    "organism": '["Plasmodium falciparum 3D7"]',
}
WHOLE = {
    "attributes": ["primary_key"],
    "pagination": {"offset": 0, "numRecords": 10000},
}
REPRESENTATIVE = [
    {"name": "representativeTranscriptOnly", "value": {}, "disabled": False}
]
BOOLEAN = "boolean_question_TranscriptRecordClasses_TranscriptRecordClass"


class Recorder:
    def __init__(self, store: WireStore, host: str = PLASMO) -> None:
        self.store = store
        self.host = host
        self.exchanges: list[Exchange] = []

    def add(
        self,
        method: str,
        path: str,
        body: object = None,
        response: object = None,
        status: int = 200,
    ) -> Exchange:
        exchange = Exchange.model_validate(
            {
                "seq": len(self.exchanges),
                "host": self.host,
                "method": method,
                "path": path,
                "body": None if body is None else json.dumps(body),
                "credential": "registered",
                "epoch": 0,
                "status": status,
                "response": None
                if response is None
                else self.store.put_body(json.dumps(response).encode()),
                "ms": 12.0,
            }
        )
        self.exchanges.append(exchange)
        return exchange

    def step(self, step_id: int, search: str, parameters: dict[str, str]) -> None:
        self.add(
            "POST",
            f"{USER}/steps",
            {"searchName": search, "searchConfig": {"parameters": parameters}},
            {"id": step_id},
        )

    def searched(self, search: str) -> None:
        self.add(
            "GET",
            f"{SERVICE}/record-types/transcript/searches/{search}",
            response={"searchData": {"urlSegment": search}},
        )

    def cassette(self, name: str = "t/one") -> Cassette:
        cassette = Cassette(
            header=CassetteHeader(cassette=name, recorded_at=RECORDED_AT),
            exchanges=self.exchanges,
        )
        self.store.write_cassette(cassette)
        return cassette


def _report(
    records: list[tuple[str, str]], total: int, display: int, view: int | None = None
) -> dict[str, object]:
    return {
        "records": [
            {
                "id": [
                    {"name": "gene_source_id", "value": gene},
                    {"name": "source_id", "value": transcript},
                    {"name": "project_id", "value": "PlasmoDB"},
                ],
                "attributes": {"primary_key": gene},
                "tables": {},
                "tableErrors": [],
                "recordClassName": "TranscriptRecordClasses.TranscriptRecordClass",
            }
            for gene, transcript in records
        ],
        "meta": {
            "totalCount": total,
            "displayTotalCount": display,
            "viewTotalCount": total if view is None else view,
            "responseCount": len(records),
            "recordClassName": "transcript",
        },
    }


def _transcripts(genes: int, extra: int) -> list[tuple[str, str]]:
    records = [(f"PF3D7_{i:07d}", f"PF3D7_{i:07d}.1") for i in range(genes)]
    records += [(f"PF3D7_{i:07d}", f"PF3D7_{i:07d}.2") for i in range(extra)]
    return records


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
        _report(records, 117, 116),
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
        _report([], 442, 440),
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
    read = _whole_step_read(wire, _transcripts(116, 1))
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
        _report(_transcripts(116, 0), 117, 116),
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
        _report(_transcripts(3, 0), 3, 3),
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
        _report(_transcripts(1, 0), 117, 116),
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
    _whole_step_read(wire, _transcripts(116, 1))
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": {"pagination": {"offset": 0, "numRecords": 0}}},
        _report([], 117, 116),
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
    _whole_step_read(wire, _transcripts(116, 1))
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": {"pagination": {"offset": 0, "numRecords": 0}}},
        _report([], 118, 116),
    )
    wire.cassette()

    with pytest.raises(ValueError, match="counts"):
        facts_from_wire(store, PLASMO, tmp_path / "facts.sqlite")


def test_a_read_after_a_parameter_edit_keys_the_new_values(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(TM)
    wire.step(9, TM, TM_VALUES)
    edited = {**TM_VALUES, "min_tm": "1"}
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
        _report([], 9, 9),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", TM, TM_VALUES)) is None
        edited_leaf = facts.leaf(leaf_key("transcript", TM, edited))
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
        _report(_transcripts(2, 0), 2, 2),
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


def test_an_orthologs_table_read_stores_relations(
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
            },
            {
                "organism": "Hammondia hammondi strain H.H.34",
                "ortho_source_id": "HHA_208030-t26_1",
                "ortho_gene_source_id": "HHA_208030",
                "is_syntenic": "yes",
                "source_id": "TGME49_208030",
            },
        ],
    )
    wire.cassette()

    with _facts(tmp_path, store, TOXO) as facts:
        assert facts.relation("TGME49_208030") == [
            Relation(
                target_gene="HHA_208030",
                organism="Hammondia hammondi strain H.H.34",
                syntenic=True,
            ),
            Relation(
                target_gene="NCLIV_010730",
                organism="Neospora caninum Liverpool",
                syntenic=False,
            ),
        ]
        assert facts.index.transcripts_of("NCLIV_010730") == []
        assert facts.keyed(read.key()) == read.response


def test_an_empty_orthologs_table_stores_no_relations(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store, TOXO)
    _orthologs_read(wire, [])
    wire.cassette()

    with _facts(tmp_path, store, TOXO) as facts:
        assert facts.relation("TGME49_208030") == []


def test_another_site_is_ignored(tmp_path: Path, store: WireStore) -> None:
    wire = Recorder(store, TOXO)
    read = _whole_step_read(wire, _transcripts(116, 1))
    _orthologs_read(wire, [])
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES)) is None
        assert facts.relation("TGME49_208030") is None
        assert facts.keyed(read.key()) is None
        assert facts.index.index_of("PF3D7_0000000.1") is None


def _combine_cassette(store: WireStore, operator: str) -> Recorder:
    wire = Recorder(store)
    wire.searched(SIGNALP)
    wire.searched(TM)
    wire.step(1, SIGNALP, SIGNALP_VALUES)
    wire.step(2, TM, TM_VALUES)
    wire.step(
        3,
        BOOLEAN,
        {
            "bq_left_op_TranscriptRecordClasses_TranscriptRecordClass": "",
            "bq_right_op_TranscriptRecordClasses_TranscriptRecordClass": "",
            "bq_operator": operator,
        },
    )
    return wire


SIGNALP_LEAF = LeafNode(key=leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
TM_LEAF = LeafNode(key=leaf_key("transcript", TM, TM_VALUES))


def test_a_strategy_tree_makes_a_combine_node(store: WireStore) -> None:
    wire = _combine_cassette(store, "MINUS")
    wire.add(
        "POST",
        f"{USER}/strategies",
        {
            "name": "s",
            "isPublic": False,
            "isSaved": False,
            "stepTree": {
                "stepId": 3,
                "primaryInput": {"stepId": 1},
                "secondaryInput": {"stepId": 2},
            },
        },
        {"id": 50},
    )

    assert recorded_trees(store, wire.cassette(), PLASMO) == {
        "1": SIGNALP_LEAF,
        "2": TM_LEAF,
        "3": CombineNode(op="MINUS", left=SIGNALP_LEAF, right=TM_LEAF),
    }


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

    assert recorded_trees(store, wire.cassette(), PLASMO)["4"] == OrthologNode(
        input=SIGNALP_LEAF,
        organisms=frozenset({"Plasmodium vivax P01", "Plasmodium knowlesi strain H"}),
        syntenic=True,
    )


def test_a_combine_whose_inputs_are_never_set_is_left_out(store: WireStore) -> None:
    wire = _combine_cassette(store, "UNION")

    assert recorded_trees(store, wire.cassette(), PLASMO) == {
        "1": SIGNALP_LEAF,
        "2": TM_LEAF,
    }


def test_an_edited_step_and_the_tree_over_it_are_left_out(store: WireStore) -> None:
    wire = _combine_cassette(store, "UNION")
    wire.add(
        "PATCH",
        f"{USER}/strategies/50",
        {
            "stepTree": {
                "stepId": 3,
                "primaryInput": {"stepId": 1},
                "secondaryInput": {"stepId": 2},
            }
        },
        status=204,
    )
    wire.add(
        "PUT",
        f"{USER}/steps/2/search-config",
        {"parameters": {**TM_VALUES, "min_tm": "1"}},
        status=204,
    )

    assert recorded_trees(store, wire.cassette(), PLASMO) == {"1": SIGNALP_LEAF}


def test_a_step_whose_inputs_change_is_left_out(store: WireStore) -> None:
    wire = _combine_cassette(store, "UNION")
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

    assert "3" not in recorded_trees(store, wire.cassette(), PLASMO)


def test_trees_on_another_site_are_ignored(store: WireStore) -> None:
    wire = Recorder(store, TOXO)
    wire.searched(SIGNALP)
    wire.step(1, SIGNALP, SIGNALP_VALUES)

    assert recorded_trees(store, wire.cassette(), PLASMO) == {}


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
        _report(_transcripts(3, 0), 3, 3),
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
        _report(_transcripts(116, 1), 117, 116, view=116),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        leaf = facts.leaf(leaf_key("transcript", SIGNALP, SIGNALP_VALUES))
        assert leaf is not None
        assert leaf.counts == Counts(total=117, display=116)
        assert leaf.bits is None


def test_an_orthologs_read_of_a_transcript_record_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.add(
        "POST",
        f"{SERVICE}/record-types/transcript/records",
        {"primaryKey": [], "tables": ["Orthologs"]},
        {"id": [{"name": "source_id", "value": "PF3D7_0100600.1"}], "tables": {}},
    )
    wire.cassette()

    with pytest.raises(ValueError, match="transcript"):
        facts_from_wire(store, PLASMO, tmp_path / "facts.sqlite")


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
        _report([], 442, 440),
    )
    wire.cassette()

    with pytest.raises(ValueError, match="search config sends filters"):
        facts_from_wire(store, PLASMO, tmp_path / "facts.sqlite")


def test_an_edit_that_sends_a_weight_is_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.step(9, TM, TM_VALUES)
    wire.add(
        "PUT",
        f"{USER}/steps/9/search-config",
        {"parameters": TM_VALUES, "wdkWeight": 5},
        status=204,
    )
    wire.cassette()

    with pytest.raises(ValueError, match="search config sends weight"):
        facts_from_wire(store, PLASMO, tmp_path / "facts.sqlite")


def test_the_default_transcript_filter_alone_is_accepted(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    wire.searched(TM)
    wire.step(9, TM, TM_VALUES)
    wire.add(
        "PUT",
        f"{USER}/steps/9/search-config",
        {
            "parameters": TM_VALUES,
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
        _report([], 9, 9),
    )
    wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.leaf(leaf_key("transcript", TM, TM_VALUES)) is not None


def test_two_whole_reads_with_other_ids_are_refused(
    tmp_path: Path, store: WireStore
) -> None:
    wire = Recorder(store)
    _whole_step_read(wire, _transcripts(116, 1))
    other = [("PF3D7_9999999", "PF3D7_9999999.1"), *_transcripts(115, 1)]
    wire.add(
        "POST",
        f"{USER}/steps/7/reports/standard",
        {"reportConfig": WHOLE},
        _report(other, 117, 116),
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
        _report(_transcripts(3, 0), 3, 3),
    )
    wire.searched(SIGNALP)
    cassette = wire.cassette()

    with _facts(tmp_path, store) as facts:
        assert facts.leaf(SIGNALP_LEAF.key) is not None
    assert recorded_trees(store, cassette, PLASMO) == {"7": SIGNALP_LEAF}
