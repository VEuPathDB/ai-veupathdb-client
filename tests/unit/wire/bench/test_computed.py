import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from pyroaring import FrozenBitMap
from tests.unit.wire.bench._wire import PLASMO, SERVICE, TM, TM_VALUES, USER

from veupathdb.json_types import JSONObject, JSONValue
from veupathdb.testing import NEEDS_QA_RECORDING
from veupathdb.testing.qa_sites import needs_qa_recording
from veupathdb.testing.wdk_fixtures import fixture_request, load_recorded
from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.bench.answer import computed
from veupathdb.testing.wire.bench.answer.model import (
    Answered,
    AnswerRequest,
    CaseState,
    Miss,
    Sized,
)
from veupathdb.testing.wire.bench.facts import FactStore, Leaf, UniverseRecord
from veupathdb.testing.wire.bench.leaf_key import leaf_key
from veupathdb.testing.wire.bench.records import Counts, RecordId
from veupathdb.testing.wire.bench.snapshot import (
    FACTS,
    Admission,
    Snapshot,
    write_snapshot,
)
from veupathdb.testing.wire.bench.tree import CombineNode, IdListNode, LeafNode, Node

PF3D7 = "Plasmodium falciparum 3D7"
SEARCHES = f"{SERVICE}/record-types/transcript/searches"
RECORDED = "answer_report_by_molecular_weight"
CASE = CaseState("case-1")
SIGNALP = "GenesWithSignalPeptide"
GENE_TYPE = "GenesByGeneType"
LENGTH = "transcript_length"


def _opened(tmp_path: Path, admitting: list[str]) -> Iterator[Snapshot]:
    wire = [WireStore(tmp_path / "wire")]
    write_snapshot(wire, PLASMO, tmp_path / "bare", assume_build=72)
    with Snapshot(tmp_path / "bare") as bare:
        facts = bare.facts.digest()
    admission = Admission(facts=facts, names=admitting)
    write_snapshot(wire, PLASMO, tmp_path / "snap", 72, admission)
    with Snapshot(tmp_path / "snap") as opened:
        opened.facts.close()
        opened.facts = FactStore.open(tmp_path / "snap" / FACTS)
        yield opened


@pytest.fixture
def snapshot(tmp_path: Path) -> Iterator[Snapshot]:
    yield from _opened(tmp_path, [])


@pytest.fixture
def admitting(tmp_path: Path) -> Iterator[Snapshot]:
    yield from _opened(tmp_path, ["tm_count"])


class Trees(CaseState):
    def __init__(self) -> None:
        super().__init__("case-1")
        self.held: dict[int, Node] = {}
        self.reports: list[int] = []

    def node(self, step_id: int) -> Node | Miss:
        tree = self.held.get(step_id)
        return Miss(reason=f"no step {step_id}") if tree is None else tree

    def reported(self, step_id: int) -> None:
        self.reports.append(step_id)


@pytest.fixture
def trees() -> Trees:
    return Trees()


def _record(gene: str, transcript: str) -> RecordId:
    return RecordId(gene=gene, transcript=transcript, project="PlasmoDB")


def _universe(
    snapshot: Snapshot, rows: list[tuple[str, str, dict[str, str | None]]]
) -> dict[str, int]:
    snapshot.facts.put_universe(
        [PF3D7],
        [
            UniverseRecord(
                id=_record(gene, transcript), organism=PF3D7, attributes=attributes
            )
            for gene, transcript, attributes in rows
        ],
    )
    at: dict[str, int] = {}
    for _, transcript, _ in rows:
        i = snapshot.facts.index.index_of(transcript)
        assert i is not None
        at[transcript] = i
    return at


def _put(
    snapshot: Snapshot,
    search: str,
    parameters: dict[str, str],
    counts: Counts,
    order: list[int] | None,
) -> str:
    key = leaf_key("transcript", search, parameters)
    snapshot.facts.put_leaf(
        key,
        Leaf(
            search=search,
            parameters=parameters,
            status=200,
            counts=counts,
            bits=None if order is None else FrozenBitMap(order),
            order=order,
            ms=40.0,
        ),
    )
    return key


def _leaf(
    snapshot: Snapshot, search: str, parameters: dict[str, str], order: list[int]
) -> str:
    counts = snapshot.facts.index.counts(FrozenBitMap(order))
    return _put(snapshot, search, parameters, counts, order)


def _count_only(
    snapshot: Snapshot, search: str, parameters: dict[str, str], counts: Counts
) -> str:
    return _put(snapshot, search, parameters, counts, None)


def _searched(search: str, body: object) -> AnswerRequest:
    return AnswerRequest(
        host=PLASMO,
        method="POST",
        path=f"{SEARCHES}/{search}/reports/standard",
        query=(),
        body=json.dumps(body).encode(),
    )


def _stepped(
    step: int, body: JSONObject, tail: str = "reports/standard"
) -> AnswerRequest:
    return AnswerRequest(
        host=PLASMO,
        method="POST",
        path=f"{USER}/steps/{step}/{tail}",
        query=(),
        body=json.dumps(body).encode(),
    )


def _served(answered: Answered | Miss) -> JSONObject:
    assert type(answered) is Answered
    assert (answered.status, answered.content_type, answered.set_cookies) == (
        200,
        "application/json",
        ("wdk_check_auth",),
    )
    body = json.loads(answered.body)
    assert isinstance(body, dict)
    return body


def _shape(value: JSONValue) -> object:
    match value:
        case dict():
            return {name: _shape(inner) for name, inner in value.items()}
        case list():
            return [_shape(value[0])] if value else []
        case _:
            return type(value).__name__


def _meta(
    counts: tuple[int, int, int, int, int],
    attributes: list[str],
    pagination: JSONObject,
) -> JSONObject:
    total, display, view, display_view, response = counts
    return {
        "displayViewTotalCount": display_view,
        "tables": [],
        "pagination": pagination,
        "cachePreviouslyExisted": True,
        "viewTotalCount": view,
        "sorting": [],
        "recordClassName": "transcript",
        "responseCount": response,
        "attributes": list(attributes),
        "totalCount": total,
        "displayTotalCount": display,
    }


def _ids(body: JSONObject) -> list[str]:
    records = body["records"]
    assert isinstance(records, list)
    transcripts: list[str] = []
    for record in records:
        assert isinstance(record, dict)
        parts = record["id"]
        assert isinstance(parts, list)
        part = parts[1]
        assert isinstance(part, dict)
        value = part["value"]
        assert isinstance(value, str)
        transcripts.append(value)
    return transcripts


@pytest.mark.skipif(
    needs_qa_recording(f"wdk/{RECORDED}.json"), reason=NEEDS_QA_RECORDING
)
def test_a_search_report_page_is_the_recorded_body(snapshot: Snapshot) -> None:
    sent = fixture_request(RECORDED).body
    assert sent is not None
    recorded = load_recorded(RECORDED).json_body()
    assert isinstance(recorded, dict)
    parameters = {
        "min_molecular_weight": "50000",
        "max_molecular_weight": "50100",
        "organism": f'["{PF3D7}"]',
    }
    order = [
        snapshot.facts.index.add(record)
        for record in (
            _record("PF3D7_0103200", "PF3D7_0103200.1"),
            _record("PF3D7_0901900", "PF3D7_0901900.1"),
            _record("PF3D7_1200100", "PF3D7_1200100.1"),
            _record("PF3D7_1400100", "PF3D7_1400100.1"),
        )
    ]
    _leaf(snapshot, "GenesByMolecularWeight", parameters, order)

    served = _served(
        computed.answer(_searched("GenesByMolecularWeight", sent), CASE, snapshot)
    )

    assert served == recorded


def test_a_count_only_search_report_gives_counts_only(snapshot: Snapshot) -> None:
    values = {"organism": f'["{PF3D7}"]', "signalp_version": "SignalP-6.0"}
    _count_only(snapshot, SIGNALP, values, Counts(total=117, display=116))
    body = {
        "searchConfig": {"parameters": values},
        "reportConfig": {"pagination": {"offset": 0, "numRecords": 0}},
    }

    served = _served(computed.answer(_searched(SIGNALP, body), CASE, snapshot))

    assert served == {
        "records": [],
        "meta": _meta((117, 116, 117, 116, 0), [], {"offset": 0, "numRecords": 0}),
    }


def _two_leaves(snapshot: Snapshot) -> tuple[dict[str, int], Node]:
    at = _universe(
        snapshot,
        [
            ("PF3D7_0200100", "PF3D7_0200100.1", {"tm_count": "1"}),
            ("PF3D7_0100100", "PF3D7_0100100.2", {"tm_count": None}),
            ("PF3D7_1000100", "PF3D7_1000100.1", {"tm_count": "4"}),
            ("PF3D7_0100100", "PF3D7_0100100.1", {"tm_count": "2"}),
        ],
    )
    left = _leaf(
        snapshot,
        SIGNALP,
        {"organism": f'["{PF3D7}"]'},
        [at["PF3D7_0200100.1"], at["PF3D7_0100100.2"]],
    )
    right = _leaf(
        snapshot,
        GENE_TYPE,
        {"organism": f'["{PF3D7}"]'},
        [at["PF3D7_1000100.1"], at["PF3D7_0100100.1"]],
    )
    return at, CombineNode(
        op="UNION", left=LeafNode(key=left), right=LeafNode(key=right)
    )


def test_a_step_page_over_a_boolean_is_in_primary_key_order(
    snapshot: Snapshot, trees: Trees
) -> None:
    _, union = _two_leaves(snapshot)
    trees.held[7] = union
    body: JSONObject = {
        "reportConfig": {
            "attributes": ["primary_key", "source_id"],
            "pagination": {"offset": 1, "numRecords": 2},
        }
    }

    served = _served(computed.answer(_stepped(7, body), trees, snapshot))

    assert served["meta"] == _meta(
        (4, 3, 4, 3, 2), ["primary_key", "source_id"], {"offset": 1, "numRecords": 2}
    )
    assert served["records"] == [
        {
            "tables": {},
            "displayName": "PF3D7_0100100",
            "recordClassName": "TranscriptRecordClasses.TranscriptRecordClass",
            "attributes": {
                "primary_key": "PF3D7_0100100",
                "source_id": "PF3D7_0100100.2",
            },
            "id": [
                {"name": "gene_source_id", "value": "PF3D7_0100100"},
                {"name": "source_id", "value": "PF3D7_0100100.2"},
                {"name": "project_id", "value": "PlasmoDB"},
            ],
            "tableErrors": [],
        },
        {
            "tables": {},
            "displayName": "PF3D7_0200100",
            "recordClassName": "TranscriptRecordClasses.TranscriptRecordClass",
            "attributes": {
                "primary_key": "PF3D7_0200100",
                "source_id": "PF3D7_0200100.1",
            },
            "id": [
                {"name": "gene_source_id", "value": "PF3D7_0200100"},
                {"name": "source_id", "value": "PF3D7_0200100.1"},
                {"name": "project_id", "value": "PlasmoDB"},
            ],
            "tableErrors": [],
        },
    ]


@pytest.mark.skipif(
    needs_qa_recording(f"wdk/{RECORDED}.json"), reason=NEEDS_QA_RECORDING
)
def test_a_step_report_has_the_recorded_field_shape(
    snapshot: Snapshot, trees: Trees
) -> None:
    recorded = load_recorded(RECORDED).json_body()
    _, union = _two_leaves(snapshot)
    trees.held[7] = union
    body: JSONObject = {
        "reportConfig": {
            "attributes": ["primary_key"],
            "pagination": {"offset": 0, "numRecords": 2},
        }
    }

    served = _served(computed.answer(_stepped(7, body), trees, snapshot))

    assert _shape(served) == _shape(recorded)
    assert list(served) == ["records", "meta"]


def test_a_report_without_pagination_gives_every_record(
    snapshot: Snapshot, trees: Trees
) -> None:
    _, union = _two_leaves(snapshot)
    trees.held[7] = union
    body: JSONObject = {"reportConfig": {"attributes": ["primary_key"]}}

    served = _served(computed.answer(_stepped(7, body), trees, snapshot))

    assert served["meta"] == _meta(
        (4, 3, 4, 3, 4), ["primary_key"], {"offset": 0, "numRecords": -1}
    )
    assert _ids(served) == [
        "PF3D7_0100100.1",
        "PF3D7_0100100.2",
        "PF3D7_0200100.1",
        "PF3D7_1000100.1",
    ]


@pytest.mark.parametrize("name", ["gene_name", "tm_count", "organism"])
def test_an_attribute_not_shown_equal_to_standard_reports_is_a_miss(
    snapshot: Snapshot, trees: Trees, name: str
) -> None:
    _, union = _two_leaves(snapshot)
    trees.held[7] = union
    body: JSONObject = {
        "reportConfig": {
            "attributes": ["primary_key", name],
            "pagination": {"offset": 0, "numRecords": 1},
        }
    }

    missed = computed.answer(_stepped(7, body), trees, snapshot)

    assert missed == Miss(
        reason=f"attribute {name} is not yet shown equal to standard reports"
    )


def test_an_attribute_the_snapshot_admits_is_served_from_the_store(
    admitting: Snapshot, trees: Trees
) -> None:
    snapshot = admitting
    _, union = _two_leaves(snapshot)
    trees.held[7] = union
    body: JSONObject = {
        "reportConfig": {
            "attributes": ["tm_count"],
            "pagination": {"offset": 1, "numRecords": 2},
        }
    }

    served = _served(computed.answer(_stepped(7, body), trees, snapshot))

    assert served["records"] == [
        {
            "tables": {},
            "displayName": "PF3D7_0100100",
            "recordClassName": "TranscriptRecordClasses.TranscriptRecordClass",
            "attributes": {"tm_count": None},
            "id": [
                {"name": "gene_source_id", "value": "PF3D7_0100100"},
                {"name": "source_id", "value": "PF3D7_0100100.2"},
                {"name": "project_id", "value": "PlasmoDB"},
            ],
            "tableErrors": [],
        },
        {
            "tables": {},
            "displayName": "PF3D7_0200100",
            "recordClassName": "TranscriptRecordClasses.TranscriptRecordClass",
            "attributes": {"tm_count": "1"},
            "id": [
                {"name": "gene_source_id", "value": "PF3D7_0200100"},
                {"name": "source_id", "value": "PF3D7_0200100.1"},
                {"name": "project_id", "value": "PlasmoDB"},
            ],
            "tableErrors": [],
        },
    ]


@pytest.mark.parametrize(
    "body",
    [
        {"reportConfig": {"attributeFormat": "text"}},
        {"reportConfig": {}, "includeEmptyTables": True},
        {"reportConfig": {"pagination": {"offset": 0, "numRecords": 1, "x": 1}}},
        {"reportConfig": {}, "viewFilters": [{"name": "v", "value": {}, "y": 2}]},
    ],
)
def test_a_report_key_the_recordings_never_send_is_a_miss(
    snapshot: Snapshot, trees: Trees, body: JSONObject
) -> None:
    _, union = _two_leaves(snapshot)
    trees.held[7] = union

    missed = computed.answer(_stepped(7, body), trees, snapshot)

    assert type(missed) is Miss
    assert missed.reason.startswith("an unread report request:")


def test_a_page_of_a_leaf_with_no_records_is_a_miss(snapshot: Snapshot) -> None:
    values = {"organism": f'["{PF3D7}"]'}
    key = _count_only(snapshot, SIGNALP, values, Counts(total=3, display=2))
    body = {
        "searchConfig": {"parameters": values},
        "reportConfig": {"pagination": {"offset": 0, "numRecords": 5}},
    }

    missed = computed.answer(_searched(SIGNALP, body), CASE, snapshot)

    assert missed == Miss(reason=f"record order of leaf {key}")


def test_an_unread_leaf_is_a_miss(snapshot: Snapshot) -> None:
    values = {"organism": f'["{PF3D7}"]'}
    body = {
        "searchConfig": {"parameters": values},
        "reportConfig": {"pagination": {"offset": 0, "numRecords": 0}},
    }

    missed = computed.answer(_searched(SIGNALP, body), CASE, snapshot)

    assert missed == Miss(reason=f"leaf {leaf_key('transcript', SIGNALP, values)}")


def test_a_threshold_leaf_is_served_in_primary_key_order(snapshot: Snapshot) -> None:
    _universe(
        snapshot,
        [
            ("PF3D7_1000100", "PF3D7_1000100.1", {"tm_count": "3"}),
            ("PF3D7_0100100", "PF3D7_0100100.1", {"tm_count": "1"}),
            ("PF3D7_0300100", "PF3D7_0300100.1", {"tm_count": "2"}),
            ("PF3D7_0200100", "PF3D7_0200100.1", {"tm_count": None}),
        ],
    )
    body: JSONObject = {
        "searchConfig": {"parameters": dict(TM_VALUES)},
        "reportConfig": {
            "attributes": ["primary_key"],
            "pagination": {"offset": 0, "numRecords": 10},
        },
    }

    served = _served(computed.answer(_searched(TM, body), CASE, snapshot))

    assert served["meta"] == _meta(
        (2, 2, 2, 2, 2), ["primary_key"], {"offset": 0, "numRecords": 10}
    )
    assert _ids(served) == ["PF3D7_0300100.1", "PF3D7_1000100.1"]


def _lengths(snapshot: Snapshot, lengths: bool) -> Node:
    rows: list[tuple[str, str, str]] = [
        ("PF3D7_0200100", "PF3D7_0200100.1", "900"),
        ("PF3D7_0100100", "PF3D7_0100100.1", "300"),
        ("PF3D7_0100100", "PF3D7_0100100.2", "1200"),
        ("PF3D7_0300100", "PF3D7_0300100.2", "500"),
        ("PF3D7_0300100", "PF3D7_0300100.1", "500"),
        ("PF3D7_0400100", "PF3D7_0400100.1", "2000"),
    ]
    at = _universe(
        snapshot,
        [
            (gene, transcript, {LENGTH: length} if lengths else {})
            for gene, transcript, length in rows
        ],
    )
    answer = [at[transcript] for _, transcript, _ in rows[:5]]
    return LeafNode(key=_leaf(snapshot, GENE_TYPE, {"organism": "x"}, answer))


def _representative(numRecords: int) -> JSONObject:
    return {
        "reportConfig": {
            "attributes": ["primary_key"],
            "pagination": {"offset": 0, "numRecords": numRecords},
        },
        "viewFilters": [
            {"name": "representativeTranscriptOnly", "value": {}, "disabled": False}
        ],
    }


def test_the_view_keeps_each_genes_longest_transcript_in_the_answers_order(
    snapshot: Snapshot, trees: Trees
) -> None:
    trees.held[7] = _lengths(snapshot, lengths=True)

    served = _served(computed.answer(_stepped(7, _representative(10)), trees, snapshot))

    assert served["meta"] == _meta(
        (5, 3, 3, 3, 3), ["primary_key"], {"offset": 0, "numRecords": 10}
    )
    assert _ids(served) == ["PF3D7_0200100.1", "PF3D7_0100100.2", "PF3D7_0300100.1"]


def test_a_length_tie_between_ids_that_fold_alike_is_a_miss(
    snapshot: Snapshot, trees: Trees
) -> None:
    at = _universe(
        snapshot,
        [
            ("PF3D7_0500100", "PF3D7_0500100.1", {LENGTH: "700"}),
            ("PF3D7_0500100", "PF3D7_0500100-1", {LENGTH: "700"}),
        ],
    )
    order = [at["PF3D7_0500100-1"], at["PF3D7_0500100.1"]]
    trees.held[7] = LeafNode(key=_leaf(snapshot, GENE_TYPE, {"organism": "x"}, order))

    missed = computed.answer(_stepped(7, _representative(5)), trees, snapshot)

    assert missed == Miss(
        reason="the longest transcript of PF3D7_0500100 under the site collation"
    )


def test_a_counts_only_view_needs_no_lengths(snapshot: Snapshot, trees: Trees) -> None:
    trees.held[7] = _lengths(snapshot, lengths=False)

    served = _served(computed.answer(_stepped(7, _representative(0)), trees, snapshot))

    assert served == {
        "records": [],
        "meta": _meta((5, 3, 3, 3, 0), ["primary_key"], {"offset": 0, "numRecords": 0}),
    }


def test_a_view_page_without_lengths_is_a_miss(
    snapshot: Snapshot, trees: Trees
) -> None:
    trees.held[7] = _lengths(snapshot, lengths=False)

    missed = computed.answer(_stepped(7, _representative(1)), trees, snapshot)

    assert type(missed) is Miss
    assert missed.reason.startswith(f"attribute {LENGTH} of ")


def test_a_counts_only_view_of_a_count_only_leaf_reads_its_stored_counts(
    snapshot: Snapshot, trees: Trees
) -> None:
    key = _count_only(snapshot, SIGNALP, {}, Counts(total=3, display=2))
    trees.held[7] = LeafNode(key=key)

    served = _served(computed.answer(_stepped(7, _representative(0)), trees, snapshot))

    assert served == {
        "records": [],
        "meta": _meta((3, 2, 2, 2, 0), ["primary_key"], {"offset": 0, "numRecords": 0}),
    }


def test_a_counts_only_view_of_a_combine_needs_its_records(
    snapshot: Snapshot, trees: Trees
) -> None:
    key = _count_only(snapshot, SIGNALP, {}, Counts(total=3, display=2))
    trees.held[7] = CombineNode(
        op="UNION", left=LeafNode(key=key), right=LeafNode(key=key)
    )

    missed = computed.answer(_stepped(7, _representative(0)), trees, snapshot)

    assert missed == Miss(reason=f"bits of leaf {key}")


def test_a_view_page_of_a_count_only_leaf_is_a_miss(
    snapshot: Snapshot, trees: Trees
) -> None:
    key = _count_only(snapshot, SIGNALP, {}, Counts(total=3, display=2))
    trees.held[7] = LeafNode(key=key)

    missed = computed.answer(_stepped(7, _representative(1)), trees, snapshot)

    assert missed == Miss(reason="records of the answer for the view")


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (
            {"reportConfig": {"sorting": [{"attributeName": "x"}]}},
            "a report under its own sorting",
        ),
        ({"reportConfig": {"tables": ["Orthologs"]}}, "tables ['Orthologs']"),
        (
            {"reportConfig": {}, "viewFilters": [{"name": "other", "value": {}}]},
            "view filter other with value {}",
        ),
        (
            {
                "reportConfig": {},
                "viewFilters": [
                    {
                        "name": "representativeTranscriptOnly",
                        "value": {"longestTranscriptRequired": False},
                    }
                ],
            },
            (
                "view filter representativeTranscriptOnly with value"
                " {'longestTranscriptRequired': False}"
            ),
        ),
    ],
)
def test_a_report_this_family_cannot_compute_is_a_miss(
    snapshot: Snapshot, trees: Trees, body: JSONObject, reason: str
) -> None:
    trees.held[7] = _lengths(snapshot, lengths=True)

    assert computed.answer(_stepped(7, body), trees, snapshot) == Miss(reason=reason)


def test_an_unread_request_body_is_a_miss(snapshot: Snapshot, trees: Trees) -> None:
    trees.held[7] = _lengths(snapshot, lengths=True)

    missed = computed.answer(_stepped(7, {}), trees, snapshot)

    assert type(missed) is Miss
    assert missed.reason.startswith("an unread report request: ")


def test_a_step_without_a_tree_is_the_state_familys_miss(
    snapshot: Snapshot, trees: Trees
) -> None:
    body: JSONObject = {"reportConfig": {}}

    assert computed.answer(_stepped(9, body), trees, snapshot) == Miss(
        reason="no step 9"
    )


def test_a_served_step_report_clears_the_steps_size(
    snapshot: Snapshot, trees: Trees
) -> None:
    trees.held[7] = _lengths(snapshot, lengths=True)

    _served(computed.answer(_stepped(7, _representative(1)), trees, snapshot))
    computed.answer(_stepped(7, {}), trees, snapshot)
    computed.answer(_stepped(8, {"reportConfig": {}}), trees, snapshot)

    assert trees.reports == [7]


@pytest.mark.parametrize(
    "tail",
    [
        "reports/attributesTabular",
        "reports/gene_name-histogram",
        "columns/gene_name/reports/byValue",
    ],
)
def test_other_computed_shapes_stay_misses(
    snapshot: Snapshot, trees: Trees, tail: str
) -> None:
    trees.held[7] = _lengths(snapshot, lengths=True)

    missed = computed.answer(_stepped(7, {}, tail), trees, snapshot)

    assert type(missed) is Miss
    assert missed.reason.startswith("the computed family does not answer POST ")


def test_a_record_type_other_than_transcript_is_a_miss(snapshot: Snapshot) -> None:
    request = AnswerRequest(
        host=PLASMO,
        method="POST",
        path=f"{SERVICE}/record-types/gene/searches/X/reports/standard",
        query=(),
        body=b"{}",
    )

    assert computed.answer(request, CASE, snapshot) == Miss(reason="record type gene")


def test_the_estimated_size_follows_a_step_edit(
    snapshot: Snapshot, trees: Trees
) -> None:
    _, union = _two_leaves(snapshot)
    assert type(union) is CombineNode
    trees.held[7] = union

    before = computed.estimated_size(7, trees, snapshot)
    trees.held[7] = union.model_copy(update={"op": "MINUS"})
    after = computed.estimated_size(7, trees, snapshot)

    assert (before, after) == (
        Sized(size=3, latency_ms=40.0),
        Sized(size=1, latency_ms=40.0),
    )
    assert computed.estimated_size(8, trees, snapshot) == Miss(reason="no step 8")


def test_an_estimated_size_over_a_missing_fact_is_a_miss(
    snapshot: Snapshot, trees: Trees
) -> None:
    trees.held[7] = LeafNode(key="unread")

    assert computed.estimated_size(7, trees, snapshot) == Miss(reason="leaf unread")


def test_estimated_size_counts_genes(snapshot: Snapshot, trees: Trees) -> None:
    trees.held[7] = _lengths(snapshot, lengths=False)

    assert computed.estimated_size(7, trees, snapshot) == Sized(size=3, latency_ms=40.0)


def test_an_answer_carries_its_slowest_leafs_latency(
    snapshot: Snapshot, trees: Trees
) -> None:
    _, union = _two_leaves(snapshot)
    trees.held[7] = union
    body: JSONObject = {"reportConfig": {"pagination": {"offset": 0, "numRecords": 0}}}

    answered = computed.answer(_stepped(7, body), trees, snapshot)

    assert type(answered) is Answered
    assert answered.latency_ms == 40.0


def test_a_size_carries_its_slowest_leafs_latency(
    snapshot: Snapshot, trees: Trees
) -> None:
    _, union = _two_leaves(snapshot)
    trees.held[7] = union

    sized = computed.estimated_size(7, trees, snapshot)

    assert type(sized) is Sized
    assert sized.latency_ms == 40.0


def _locus_universe(snapshot: Snapshot) -> dict[str, int]:
    snapshot.facts.put_site_organisms([PF3D7])
    snapshot.facts.put_alias_table(PF3D7, [])
    return _universe(
        snapshot,
        [
            ("PF3D7_0100100", "PF3D7_0100100.1", {LENGTH: "900"}),
            ("PF3D7_0200100", "PF3D7_0200100.2", {LENGTH: "700"}),
            ("PF3D7_0200100", "PF3D7_0200100.1", {LENGTH: "800"}),
            ("PF3D7_0300100", "PF3D7_0300100.1", {LENGTH: "600"}),
        ],
    )


def _locus_ids(served: Answered | Miss) -> tuple[list[str], JSONValue]:
    assert type(served) is Answered
    body: JSONValue = json.loads(served.body)
    assert isinstance(body, dict)
    records = body["records"]
    assert isinstance(records, list)
    return [_source_id(record) for record in records], body["meta"]


def _source_id(record: JSONValue) -> str:
    assert isinstance(record, dict)
    parts = record["id"]
    assert isinstance(parts, list)
    named = [part for part in parts if isinstance(part, dict)]
    return str(next(part["value"] for part in named if part["name"] == "source_id"))


def test_a_locus_tag_report_pages_in_input_order(
    snapshot: Snapshot, trees: Trees
) -> None:
    _locus_universe(snapshot)
    trees.held[7] = IdListNode(
        key="ids", ids=("pf3d7_0300100", "PF3D7_0200100", "PF3D7_0100100.1")
    )
    body: JSONObject = {
        "reportConfig": {
            "attributes": ["primary_key"],
            "pagination": {"offset": 1, "numRecords": 2},
        }
    }

    ids, meta = _locus_ids(computed.answer(_stepped(7, body), trees, snapshot))

    assert ids == ["PF3D7_0200100.1", "PF3D7_0200100.2"]
    assert isinstance(meta, dict)
    assert (meta["totalCount"], meta["displayTotalCount"]) == (4, 3)


def test_a_locus_tag_search_report_reads_the_case_dataset(
    snapshot: Snapshot,
) -> None:
    _locus_universe(snapshot)
    case = CaseState("case-1")
    dataset = case.dataset(["PF3D7_0100100"])
    body = {
        "searchConfig": {"parameters": {"ds_gene_ids": str(dataset)}},
        "reportConfig": {"attributes": ["primary_key"]},
    }
    unmade = {
        "searchConfig": {"parameters": {"ds_gene_ids": "1"}},
        "reportConfig": {"attributes": ["primary_key"]},
    }

    ids, _ = _locus_ids(
        computed.answer(_searched("GeneByLocusTag", body), case, snapshot)
    )
    missed = computed.answer(_searched("GeneByLocusTag", unmade), case, snapshot)

    assert ids == ["PF3D7_0100100.1"]
    assert missed == Miss(reason="dataset 1 is not in the case")
