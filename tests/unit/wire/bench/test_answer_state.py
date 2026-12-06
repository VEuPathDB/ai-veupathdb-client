import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from tests.unit.wire.bench._wire import PLASMO, SERVICE, USER, Recorder

from veupathdb.json_types import JSONObject, JSONValue
from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.bench.answer import computed, keyed, state
from veupathdb.testing.wire.bench.answer.admission import admitted
from veupathdb.testing.wire.bench.answer.model import (
    DATASET_ID_BASE,
    STEP_ID_BASE,
    STRATEGY_ID_BASE,
    Answered,
    AnswerRequest,
    CaseState,
    LeafStep,
    Miss,
    Sized,
    StepRecord,
)
from veupathdb.testing.wire.bench.answer.state_json import read_parameters
from veupathdb.testing.wire.bench.leaf_key import leaf_key
from veupathdb.testing.wire.bench.shapes import field_shape
from veupathdb.testing.wire.bench.snapshot import (
    Snapshot,
    SnapshotRefusedError,
    write_snapshot,
)
from veupathdb.testing.wire.bench.tree import CombineNode, IdListNode, LeafNode
from veupathdb.testing.wire.key import FAKE_USER_ID
from veupathdb.testing.wire.models import Exchange

RECORDED: JSONObject = json.loads(
    (Path(__file__).parent / "state_recorded.json").read_text()
)
BOOLEAN = "boolean_question_TranscriptRecordClasses_TranscriptRecordClass"
LEFT = "bq_left_op_TranscriptRecordClasses_TranscriptRecordClass"
RIGHT = "bq_right_op_TranscriptRecordClasses_TranscriptRecordClass"
GO = "GenesByGoTerm"
CHIP = "GenesByChIPchippfal3D7_chipChipExper_Till_Voss_RSRC"
GENE_SEARCH = "GenesByGeneIds"
LOCUS_TAG = "GeneByLocusTag"
GO_BASE = {
    "organism": '["Plasmodium falciparum 3D7"]',
    "go_term": "N/A",
    "go_term_evidence": '["Curated", "Computed"]',
    "go_term_slim": "No",
}
GO_ONE = {**GO_BASE, "go_typeahead": '["GO:0044217"]'}
GO_TWO = {**GO_BASE, "go_typeahead": '["GO:0044403"]'}
GO_THREE = {**GO_BASE, "go_typeahead": '["GO:0000001"]'}
CHIP_VALUES = {
    "chipchip_samples_pfal3D7_chipChipExper_Till_Voss_RSRC": '{"filters":[]}',
    "chip_distance": "1000",
    "chip_direction": "Either",
    "chip_score": "0",
}
GENE_VALUES = {"ids": "PF3D7_0100100"}
STRATEGIES = f"{USER}/strategies"
STEPS = f"{USER}/steps"
COUNT_ONLY = {"pagination": {"offset": 0, "numRecords": 0}}
SLOW_MS = 12_000
GO_REFUSED = {**GO_BASE, "organism": '["Haemoproteidae"]'}
REFUSED = (
    b'{"level":"SEMANTIC","isValid":false,"errors":{"general":[],"byKey":'
    b'{"organism":["Number of selected values (0) is not allowed."]}}}'
)
NOT_FOUND = "Resource 'Strategy ID 1905002501' does not exist."


def _counted(wire: Recorder, record_type: str, search: str, values: object) -> None:
    wire.add(
        "POST",
        f"{SERVICE}/record-types/{record_type}/searches/{search}/reports/standard",
        {"searchConfig": {"parameters": values}, "reportConfig": COUNT_ONLY},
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


def _recorded_state(wire: Recorder) -> None:
    for name, held in _object(RECORDED["definitions"]).items():
        wire.add(
            "GET",
            f"{SERVICE}/record-types/transcript/searches/{name}",
            response={"searchData": held},
        )
    create = _object(RECORDED["step_create"])
    wire.add("POST", STEPS, create["request"], create["response"])
    wire.add("GET", f"{STEPS}/227426360", response=RECORDED["leaf_read"])
    leaf = _object(RECORDED["leaf_read"])
    config = _object(leaf["searchConfig"])
    go_two = {**_object(config["parameters"]), "go_typeahead": GO_TWO["go_typeahead"]}
    for made_id, search, sent, read in (
        (227426370, GO, GO_TWO, go_two),
        (227426380, CHIP, CHIP_VALUES, CHIP_VALUES),
    ):
        wire.add(
            "POST",
            STEPS,
            {"searchName": search, "searchConfig": {"parameters": sent}},
            {"id": made_id},
        )
        wire.add(
            "GET",
            f"{STEPS}/{made_id}",
            response={
                **leaf,
                "id": made_id,
                "searchName": search,
                "searchConfig": {**config, "parameters": read},
            },
        )
    made = _object(RECORDED["strategy_create"])
    wire.add("POST", STRATEGIES, made["request"], made["response"])
    wire.add(
        "POST",
        STRATEGIES,
        {
            "name": "seeded",
            "isPublic": False,
            "isSaved": False,
            "stepTree": {"stepId": 227426360},
        },
        {"id": 214698030},
    )
    wire.add("GET", f"{STRATEGIES}/214698000", response=RECORDED["strategy_read"])
    wire.add("GET", STRATEGIES, response=[RECORDED["list_item"]])
    wire.add(
        "POST",
        f"{STRATEGIES}/214698000/duplicated-step-tree",
        {},
        RECORDED["duplicated"],
    )
    wire.add(
        "POST",
        f"{USER}/datasets",
        {"sourceType": "idList", "sourceContent": {"ids": ["PF3D7_0102600"]}},
        {"id": 202375310},
    )
    wire.add("PATCH", f"{STRATEGIES}/214698090", {"name": "n"}, status=204)
    wire.add(
        "PUT",
        f"{STRATEGIES}/214696050/step-tree",
        {
            "stepTree": {
                "stepId": 227421580,
                "primaryInput": {"stepId": 227421560},
                "secondaryInput": {"stepId": 227421570},
            }
        },
        status=204,
    )
    wire.add(
        "PUT",
        f"{STEPS}/227424440/search-config",
        {"parameters": GO_ONE, "columnFilters": {}, "wdkWeight": 0},
        status=204,
    )
    wire.add("DELETE", f"{STEPS}/227424440", status=204)
    wire.add("DELETE", f"{STRATEGIES}/214698000", status=204)
    for method in ("GET", "DELETE"):
        wire.add_raw(method, f"{STRATEGIES}/1905002501", None, NOT_FOUND.encode(), 404)
    wire.add_raw(
        "POST",
        STEPS,
        {"searchName": GO, "searchConfig": {"parameters": GO_REFUSED}},
        REFUSED,
        422,
    )


PERMISSIONS: JSONObject = {
    "perDataset": {
        "DS_1": {"studyId": "STUDY_1", "isUserStudy": False, "isManager": False},
        "EDAUD_2": {"studyId": "STUDY_2", "isUserStudy": True, "isManager": True},
        "DS_3": {"studyId": "STUDY_3", "isUserStudy": False, "isManager": False},
    }
}
STUDIES: JSONObject = {
    "studies": [
        {"id": "STUDY_1", "datasetId": "DS_1", "sourceType": "curated"},
        {"id": "STUDY_2", "datasetId": "EDAUD_2", "sourceType": "user_submitted"},
    ]
}


def _written(tmp_path: Path, build: int) -> Path:
    store = WireStore(tmp_path / "wire")
    wire = Recorder(store)
    _counted(wire, "transcript", GO, GO_ONE)
    _counted(wire, "transcript", GO, GO_TWO)
    _counted(wire, "transcript", GO, GO_THREE)
    _counted(wire, "transcript", CHIP, CHIP_VALUES)
    _counted(wire, "gene", GENE_SEARCH, GENE_VALUES)
    wire.add(
        "GET",
        f"{SERVICE}/record-types/transcript/searches/{LOCUS_TAG}",
        response={"searchData": {"urlSegment": LOCUS_TAG}},
    )
    _recorded_state(wire)
    wire.add("GET", "/eda/permissions", response=PERMISSIONS)
    wire.add("GET", "/eda/studies", response=STUDIES)
    wire.add("GET", "/eda/studies/STUDY_9", response={"study": {"isUserStudy": True}})
    wire.add("GET", "/eda/studies/STUDY_1", response={"study": {"isUserStudy": False}})
    wire.add("POST", "/eda/studies/STUDY_2/entities/E/count", {}, {"count": 3})
    wire.cassette()
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=build)
    return tmp_path / "snap"


@pytest.fixture
def snapshot(tmp_path: Path) -> Iterator[Snapshot]:
    with Snapshot(_written(tmp_path, 72)) as opened:
        yield opened


@pytest.fixture(autouse=True)
def sized(monkeypatch: pytest.MonkeyPatch) -> None:
    def seven(step_id: int, case: CaseState, snapshot: Snapshot) -> Sized:
        return Sized(size=7, latency_ms=float(SLOW_MS + step_id - STEP_ID_BASE))

    monkeypatch.setattr(computed, "estimated_size", seven)


def _object(value: JSONValue) -> JSONObject:
    assert isinstance(value, dict)
    return value


def _send(
    snapshot: Snapshot,
    case: CaseState,
    method: str,
    path: str,
    body: object = None,
) -> Answered | Miss:
    request = AnswerRequest(
        host=PLASMO,
        method=method,
        path=path,
        query=(),
        body=b"" if body is None else json.dumps(body).encode(),
    )
    return state.answer(request, case, snapshot)


def _answered(answered: Answered | Miss) -> Answered:
    assert isinstance(answered, Answered), answered
    return answered


def _json(answered: Answered | Miss) -> JSONValue:
    held: JSONValue = json.loads(_answered(answered).body)
    return held


def _missed(answered: Answered | Miss) -> str:
    assert isinstance(answered, Miss), answered
    return answered.reason


def _step(
    snapshot: Snapshot,
    case: CaseState,
    search: str,
    values: dict[str, str],
    name: str | None = None,
) -> int:
    parameters: JSONObject = dict(values)
    body: JSONObject = {
        "searchName": search,
        "searchConfig": {"parameters": parameters},
    }
    if name is not None:
        body["customName"] = name
    created = _object(_json(_send(snapshot, case, "POST", STEPS, body)))
    minted = created["id"]
    assert isinstance(minted, int)
    return minted


def _combine(snapshot: Snapshot, case: CaseState, op: str) -> int:
    return _step(
        snapshot,
        case,
        BOOLEAN,
        {LEFT: "", RIGHT: "", "bq_operator": op},
        "Union",
    )


def _recorded_strategy(snapshot: Snapshot, case: CaseState) -> tuple[int, list[int]]:
    one = _step(snapshot, case, GO, GO_ONE, "GO one")
    two = _step(snapshot, case, GO, GO_TWO, "GO two")
    inner = _combine(snapshot, case, "UNION")
    chip = _step(snapshot, case, CHIP, CHIP_VALUES, "ChIP")
    root = _combine(snapshot, case, "UNION")
    tree = {
        "stepId": root,
        "primaryInput": {
            "stepId": inner,
            "primaryInput": {"stepId": one},
            "secondaryInput": {"stepId": two},
        },
        "secondaryInput": {"stepId": chip},
    }
    made = _object(
        _json(
            _send(
                snapshot,
                case,
                "POST",
                STRATEGIES,
                {"name": "s", "isPublic": False, "isSaved": False, "stepTree": tree},
            )
        )
    )
    strategy = made["id"]
    assert isinstance(strategy, int)
    return strategy, [root, inner, one, two, chip]


def test_a_created_leaf_step_reads_back_in_the_recorded_field_shape(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    step = _step(snapshot, case, GO, GO_ONE, "GO one")

    read = _object(_json(_send(snapshot, case, "GET", f"{STEPS}/{step}")))

    assert step == STEP_ID_BASE
    assert field_shape(read) == field_shape(RECORDED["leaf_read"])
    assert read["customName"] == "GO one"
    assert read["displayName"] == "GO Term"
    assert read["strategyId"] is None
    assert read["searchConfig"] == {
        "wdkWeight": 0,
        "columnFilters": {},
        "filters": [
            {
                "name": "matched_transcript_filter_array",
                "disabled": False,
                "value": {"values": ["Y"]},
            }
        ],
        "parameters": {**GO_ONE, "go_term_evidence": '["Curated","Computed"]'},
    }


def test_a_multi_pick_value_no_recording_read_back_is_a_miss_on_the_read(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    step = _step(snapshot, case, GO, GO_THREE, "GO three")

    missed = _send(snapshot, case, "GET", f"{STEPS}/{step}")

    assert _missed(missed) == (
        f"the read-back form of {GO} go_typeahead {GO_THREE['go_typeahead']}"
        " is not learned"
    )


def _recorded_step(parameters: dict[str, str]) -> StepRecord:
    return StepRecord(
        id=STEP_ID_BASE,
        search=GO,
        record_type="transcript",
        parameters=parameters,
        custom_name=None,
        form=LeafStep(node=LeafNode(key="k")),
        created=0,
    )


@pytest.mark.parametrize(
    ("name", "value"), [("go_term", "GO:1"), ("go_term_slim", "Yes")]
)
def test_a_scalar_value_no_recording_read_back_reads_as_sent(
    snapshot: Snapshot, name: str, value: str
) -> None:
    read = read_parameters(_recorded_step({**GO_ONE, name: value}), snapshot)

    assert not isinstance(read, Miss)
    assert read[name] == value


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("go_term", '["GO:1"]'),
        ("go_term_slim", '{"a": 1}'),
        ("go_typeahead", '["GO:9"]'),
        ("go_unknown", "1"),
    ],
)
def test_an_unlearned_json_or_untyped_value_is_a_miss(
    snapshot: Snapshot, name: str, value: str
) -> None:
    read = read_parameters(_recorded_step({**GO_ONE, name: value}), snapshot)

    assert read == Miss(
        reason=f"the read-back form of {GO} {name} {value} is not learned"
    )


def test_a_created_combine_reads_back_with_the_recorded_union_filter(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    step = _combine(snapshot, case, "UNION")

    read = _object(_json(_send(snapshot, case, "GET", f"{STEPS}/{step}")))

    assert field_shape(read) == field_shape(RECORDED["combine_read"])
    assert _object(read["searchConfig"])["filters"] == [
        {
            "name": "gene_boolean_filter_array",
            "disabled": False,
            "value": {"values": ["YY", "YN", "NY"]},
        }
    ]


def test_an_unsent_custom_name_reads_as_the_search_name_as_recorded(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    step = _step(snapshot, case, GO, GO_ONE)

    read = _object(_json(_send(snapshot, case, "GET", f"{STEPS}/{step}")))

    assert read["customName"] == GO
    assert read["baseCustomName"] == GO


def test_a_created_strategy_reads_back_in_the_recorded_field_shape(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    strategy, (root, inner, one, two, chip) = _recorded_strategy(snapshot, case)

    read = _object(_json(_send(snapshot, case, "GET", f"{STRATEGIES}/{strategy}")))

    assert strategy == STRATEGY_ID_BASE
    assert field_shape(read) == field_shape(RECORDED["strategy_read"])
    assert read["rootStepId"] == root
    assert read["estimatedSize"] == -1
    assert read["leafAndTransformStepCount"] == 3
    assert read["nameOfFirstStep"] == "GO Term"
    assert read["description"] == ""
    assert read["stepTree"] == {
        "stepId": root,
        "primaryInput": {
            "stepId": inner,
            "primaryInput": {"stepId": one},
            "secondaryInput": {"stepId": two},
        },
        "secondaryInput": {"stepId": chip},
    }
    steps = _object(read["steps"])
    held = _object(steps[str(inner)])
    assert held["estimatedSize"] == 7
    assert held["strategyId"] == strategy
    assert held["validation"] == {"level": "SEMANTIC", "isValid": True}
    assert _object(held["searchConfig"])["parameters"] == {
        LEFT: str(one),
        RIGHT: str(two),
        "bq_operator": "UNION",
    }


def test_a_step_read_carries_its_size_only_after_a_strategy_read_sized_it(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    strategy, (root, *_) = _recorded_strategy(snapshot, case)

    before = _object(_json(_send(snapshot, case, "GET", f"{STEPS}/{root}")))
    _send(snapshot, case, "GET", f"{STRATEGIES}/{strategy}")
    after = _object(_json(_send(snapshot, case, "GET", f"{STEPS}/{root}")))

    assert "estimatedSize" not in before
    assert after["estimatedSize"] == 7
    assert after["validation"] == {"level": "RUNNABLE", "isValid": True}


def test_a_report_on_a_sized_step_unsizes_it_as_twenty_recorded_reads_show(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    strategy, (root, *_) = _recorded_strategy(snapshot, case)
    _send(snapshot, case, "GET", f"{STRATEGIES}/{strategy}")

    case.reported(root)
    step = _object(_json(_send(snapshot, case, "GET", f"{STEPS}/{root}")))
    listed = _json(_send(snapshot, case, "GET", STRATEGIES))

    assert "estimatedSize" not in step
    assert isinstance(listed, list)
    assert "estimatedSize" not in _object(listed[0])


def test_a_read_that_carries_sizes_carries_their_slowest_latency(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    strategy, (root, *_) = _recorded_strategy(snapshot, case)

    unsized = _answered(_send(snapshot, case, "GET", f"{STEPS}/{root}"))
    read = _answered(_send(snapshot, case, "GET", f"{STRATEGIES}/{strategy}"))
    listed = _answered(_send(snapshot, case, "GET", STRATEGIES))
    sized = _answered(_send(snapshot, case, "GET", f"{STEPS}/{root}"))

    slowest = float(SLOW_MS + max(case.steps) - STEP_ID_BASE)
    assert unsized.latency_ms == 0.0
    assert read.latency_ms == slowest
    assert listed.latency_ms == sized.latency_ms == SLOW_MS + root - STEP_ID_BASE


def test_the_case_tree_is_the_evaluator_node_of_the_root(snapshot: Snapshot) -> None:
    case = CaseState("a")
    _, (root, _, _, _, chip) = _recorded_strategy(snapshot, case)

    node = case.node(root)

    assert isinstance(node, CombineNode)
    assert node.op == "UNION"
    assert node.right == LeafNode(key=leaf_key("transcript", CHIP, CHIP_VALUES))
    assert case.node(chip) == node.right


def test_the_list_holds_each_strategy_in_the_recorded_item_field_shape(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    _recorded_strategy(snapshot, case)

    listed = _json(_send(snapshot, case, "GET", STRATEGIES))

    assert isinstance(listed, list)
    assert [field_shape(item) for item in listed] == [
        field_shape(RECORDED["list_item"])
    ]


def test_the_list_is_newest_write_first_as_recorded_lists_are(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    first, _ = _recorded_strategy(snapshot, case)
    second, _ = _recorded_strategy(snapshot, case)

    renamed = _send(snapshot, case, "PATCH", f"{STRATEGIES}/{first}", {"name": "r"})
    listed = _json(_send(snapshot, case, "GET", STRATEGIES))

    assert _answered(renamed).status == 204
    assert isinstance(listed, list)
    assert [(_object(i)["strategyId"], _object(i)["name"]) for i in listed] == [
        (first, "r"),
        (second, "s"),
    ]


def test_a_soft_delete_hides_the_strategy_and_keeps_its_steps_readable(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    strategy, (root, *_) = _recorded_strategy(snapshot, case)

    deleted = _send(snapshot, case, "DELETE", f"{STRATEGIES}/{strategy}")
    listed = _json(_send(snapshot, case, "GET", STRATEGIES))
    step = _object(_json(_send(snapshot, case, "GET", f"{STEPS}/{root}")))

    assert _answered(deleted).status == 204
    assert listed == []
    assert step["strategyId"] == strategy
    assert "deleted" in _missed(
        _send(snapshot, case, "GET", f"{STRATEGIES}/{strategy}")
    )


def test_a_strategy_the_case_never_made_is_the_recorded_404(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")

    read = _answered(_send(snapshot, case, "GET", f"{STRATEGIES}/123"))
    deleted = _answered(_send(snapshot, case, "DELETE", f"{STRATEGIES}/123"))

    assert (read.status, read.body) == (
        404,
        b"Resource 'Strategy ID 123' does not exist.",
    )
    assert deleted.status == 404


def test_a_step_tree_put_orphans_the_steps_it_drops(snapshot: Snapshot) -> None:
    case = CaseState("a")
    strategy, (root, inner, one, two, chip) = _recorded_strategy(snapshot, case)

    put = _send(
        snapshot,
        case,
        "PUT",
        f"{STRATEGIES}/{strategy}/step-tree",
        {
            "stepTree": {
                "stepId": inner,
                "primaryInput": {"stepId": one},
                "secondaryInput": {"stepId": two},
            }
        },
    )
    dropped = _object(_json(_send(snapshot, case, "GET", f"{STEPS}/{root}")))
    read = _object(_json(_send(snapshot, case, "GET", f"{STRATEGIES}/{strategy}")))

    assert _answered(put).status == 204
    assert dropped["strategyId"] is None
    assert _object(dropped["searchConfig"])["parameters"] == {
        LEFT: "",
        RIGHT: "",
        "bq_operator": "UNION",
    }
    assert read["rootStepId"] == inner
    assert sorted(_object(read["steps"])) == sorted(str(s) for s in (inner, one, two))
    assert case.steps[chip].strategy is None


def test_a_duplicated_tree_mints_copies_in_the_recorded_preorder(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    strategy, _ = _recorded_strategy(snapshot, case)

    copied = _json(
        _send(
            snapshot, case, "POST", f"{STRATEGIES}/{strategy}/duplicated-step-tree", {}
        )
    )

    base = STEP_ID_BASE + 5
    assert copied == {
        "stepTree": {
            "stepId": base,
            "primaryInput": {
                "stepId": base + 1,
                "primaryInput": {"stepId": base + 2},
                "secondaryInput": {"stepId": base + 3},
            },
            "secondaryInput": {"stepId": base + 4},
        }
    }
    assert field_shape(copied) == field_shape(RECORDED["duplicated"])
    assert case.steps[base].strategy is None


def test_a_search_config_edit_changes_the_leaf(snapshot: Snapshot) -> None:
    case = CaseState("a")
    step = _step(snapshot, case, GO, GO_ONE, "GO")

    edited = _send(
        snapshot, case, "PUT", f"{STEPS}/{step}/search-config", {"parameters": GO_TWO}
    )

    assert _answered(edited).status == 204
    assert case.node(step) == LeafNode(key=leaf_key("transcript", GO, GO_TWO))


def test_an_orphan_step_is_deleted_softly_and_reads_no_more(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    step = _step(snapshot, case, GO, GO_ONE, "GO")

    deleted = _send(snapshot, case, "DELETE", f"{STEPS}/{step}")

    assert _answered(deleted).status == 204
    assert case.steps[step].deleted
    assert "not in the case" in _missed(_send(snapshot, case, "GET", f"{STEPS}/{step}"))


def test_a_step_inside_a_strategy_cannot_be_deleted_without_a_recorded_409(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    _, (root, *_) = _recorded_strategy(snapshot, case)

    assert "inside a strategy" in _missed(
        _send(snapshot, case, "DELETE", f"{STEPS}/{root}")
    )


def _dataset(snapshot: Snapshot, case: CaseState, ids: list[str]) -> Answered | Miss:
    body = {"sourceType": "idList", "sourceContent": {"ids": ids}}
    return _send(snapshot, case, "POST", f"{USER}/datasets", body)


def test_a_dataset_keeps_its_ids_verbatim_and_reuses_one_content(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")

    first = _json(_dataset(snapshot, case, ["PF3D7_0102600", "unknown "]))
    other = _json(_dataset(snapshot, case, ["PF3D7_0102600"]))
    again = _json(_dataset(snapshot, case, ["PF3D7_0102600 unknown "]))
    empty = _dataset(snapshot, case, [])

    assert (first, other, again) == (
        {"id": DATASET_ID_BASE},
        {"id": DATASET_ID_BASE + 1},
        {"id": DATASET_ID_BASE},
    )
    assert case.datasets == {
        DATASET_ID_BASE: ["PF3D7_0102600", "unknown "],
        DATASET_ID_BASE + 1: ["PF3D7_0102600"],
    }
    assert _missed(empty) == "an empty id list"


def test_a_locus_tag_step_over_a_case_dataset_is_an_id_list(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    _dataset(snapshot, case, ["PF3D7_0102600", "PF3D7_0100100.1"])
    values = {"ds_gene_ids": str(DATASET_ID_BASE)}

    step = _step(snapshot, case, LOCUS_TAG, values)
    unmade = _send(
        snapshot,
        case,
        "POST",
        STEPS,
        {
            "searchName": LOCUS_TAG,
            "searchConfig": {"parameters": {"ds_gene_ids": "400000099"}},
        },
    )

    assert case.node(step) == IdListNode(
        key=leaf_key("transcript", LOCUS_TAG, values),
        ids=("PF3D7_0102600", "PF3D7_0100100.1"),
    )
    assert _missed(unmade) == "dataset 400000099 is not in the case"


def test_a_leaf_the_snapshot_cannot_answer_is_a_miss(snapshot: Snapshot) -> None:
    case = CaseState("a")
    body = {"searchName": GO, "searchConfig": {"parameters": GO_BASE}}

    assert "not in the snapshot" in _missed(_send(snapshot, case, "POST", STEPS, body))
    assert case.steps == {}


def test_a_search_of_no_known_record_type_is_a_miss(snapshot: Snapshot) -> None:
    case = CaseState("a")
    body = {"searchName": "GenesByNothing", "searchConfig": {"parameters": {}}}

    assert "record type" in _missed(_send(snapshot, case, "POST", STEPS, body))


def test_a_combine_over_two_record_types_is_a_miss(snapshot: Snapshot) -> None:
    case = CaseState("a")
    gene = _step(snapshot, case, GENE_SEARCH, GENE_VALUES, "gene")
    one = _step(snapshot, case, GO, GO_ONE, "GO")
    root = _combine(snapshot, case, "INTERSECT")
    tree = {
        "stepId": root,
        "primaryInput": {"stepId": one},
        "secondaryInput": {"stepId": gene},
    }

    missed = _send(snapshot, case, "POST", STRATEGIES, {"name": "s", "stepTree": tree})

    assert "record types" in _missed(missed)


def test_a_combine_without_two_inputs_is_a_miss(snapshot: Snapshot) -> None:
    case = CaseState("a")
    one = _step(snapshot, case, GO, GO_ONE, "GO")
    root = _combine(snapshot, case, "INTERSECT")
    tree = {"stepId": root, "primaryInput": {"stepId": one}}

    missed = _send(snapshot, case, "POST", STRATEGIES, {"name": "s", "stepTree": tree})

    assert "inputs" in _missed(missed)


def test_a_step_of_another_strategy_cannot_join_a_tree(snapshot: Snapshot) -> None:
    case = CaseState("a")
    _, (root, *_) = _recorded_strategy(snapshot, case)

    missed = _send(
        snapshot, case, "POST", STRATEGIES, {"name": "t", "stepTree": {"stepId": root}}
    )

    assert "belongs to strategy" in _missed(missed)


def test_ids_are_the_same_on_two_runs_of_one_case(snapshot: Snapshot) -> None:
    runs = []
    for _ in range(2):
        case = CaseState("a")
        strategy, _ = _recorded_strategy(snapshot, case)
        runs.append(_answered(_send(snapshot, case, "GET", f"{STRATEGIES}/{strategy}")))

    assert runs[0] == runs[1]


def test_two_cases_have_separate_ids_and_state(snapshot: Snapshot) -> None:
    first, second = CaseState("a"), CaseState("b")
    made = _step(snapshot, first, GO, GO_ONE, "GO")
    _recorded_strategy(snapshot, first)

    missed = _send(snapshot, second, "GET", f"{STEPS}/{made}")
    listed = _json(_send(snapshot, second, "GET", STRATEGIES))
    other = _step(snapshot, second, GO, GO_TWO, "GO")

    assert made == other == STEP_ID_BASE
    assert "not in the case" in _missed(missed)
    assert listed == []
    assert first.steps[made].parameters == GO_ONE
    assert second.steps[other].parameters == GO_TWO


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("POST", f"{STEPS}/1/analyses"),
        ("GET", f"{STEPS}/1/analysis-types/go-enrichment"),
        ("POST", "/eda/users/900000001/analyses/p"),
        ("GET", "/vdi/datasets"),
    ],
)
def test_eda_vdi_and_step_analyses_stay_misses(
    snapshot: Snapshot, method: str, path: str
) -> None:
    assert "not served" in _missed(_send(snapshot, CaseState("a"), method, path, {}))


def test_another_user_is_refused_at_admission() -> None:
    request = AnswerRequest(
        host=PLASMO,
        method="GET",
        path=f"{SERVICE}/users/12/strategies",
        query=(),
        body=b"",
    )

    assert admitted(request, "state") == Miss(reason="user 12 is not the bench user")


def test_a_seed_applies_recorded_writes_under_minted_ids(snapshot: Snapshot) -> None:
    case = CaseState("a")
    created = [
        e
        for e in snapshot.state
        if e.method == "POST"
        and e.path == STEPS
        and e.status == 200
        and b"0044217" in e.request_bytes()
    ]
    seeded = [
        e
        for e in snapshot.state
        if e.method == "POST"
        and e.path == STRATEGIES
        and b"seeded" in e.request_bytes()
    ]

    applied = [state.apply_seed(e, case, snapshot) for e in [*created, *seeded]]

    assert applied == [None, None]
    assert case.strategies[STRATEGY_ID_BASE].root == STEP_ID_BASE
    assert case.strategies[STRATEGY_ID_BASE].name == "seeded"
    assert case.steps[STEP_ID_BASE].strategy == STRATEGY_ID_BASE
    assert case.steps[STEP_ID_BASE].parameters == GO_ONE


def test_a_seed_whose_answer_is_not_in_the_snapshot_is_a_miss(
    snapshot: Snapshot, tmp_path: Path
) -> None:
    elsewhere = Recorder(WireStore(tmp_path / "elsewhere"))
    elsewhere.step(5, GO, GO_ONE)

    missed = state.apply_seed(elsewhere.exchanges[0], CaseState("a"), snapshot)

    assert missed is not None
    assert "not in the snapshot" in missed.reason


def test_a_refusal_of_a_body_the_family_cannot_key_is_not_replayed(
    tmp_path: Path,
) -> None:
    store = WireStore(tmp_path / "wire")
    wire = Recorder(store)
    weighted = {"parameters": GO_REFUSED, "wdkWeight": 5}
    wire.add_raw(
        "POST", STEPS, {"searchName": GO, "searchConfig": weighted}, REFUSED, 422
    )
    wire.cassette()
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)
    sent = {"searchName": GO, "searchConfig": {"parameters": GO_REFUSED}}

    with Snapshot(tmp_path / "snap") as opened:
        missed = _send(opened, CaseState("a"), "POST", STEPS, sent)

    assert "record type of search" in _missed(missed)


def test_the_eda_permissions_hold_no_user_study(snapshot: Snapshot) -> None:
    held = _json(_send(snapshot, CaseState("a"), "GET", "/eda/permissions"))

    assert held == {
        "perDataset": {
            "DS_1": {"studyId": "STUDY_1", "isUserStudy": False, "isManager": False},
            "DS_3": {"studyId": "STUDY_3", "isUserStudy": False, "isManager": False},
        }
    }


def test_the_eda_study_list_holds_no_user_study(snapshot: Snapshot) -> None:
    held = _json(_send(snapshot, CaseState("a"), "GET", "/eda/studies"))

    assert held == {
        "studies": [{"id": "STUDY_1", "datasetId": "DS_1", "sourceType": "curated"}]
    }


@pytest.mark.parametrize(
    "search",
    [
        "TranscriptRecordClasses_TranscriptRecordClassByRealtimeBasket",
        "TranscriptRecordClasses_TranscriptRecordClassBySnapshotBasket",
        "GenesByDESeqUserDataset",
        "GenesByUserDatasetGeneList",
    ],
)
def test_a_step_over_the_accounts_basket_or_datasets_is_a_miss(
    snapshot: Snapshot, search: str
) -> None:
    missed = _send(
        snapshot,
        CaseState("a"),
        "POST",
        STEPS,
        {"searchName": search, "searchConfig": {"parameters": {}}},
    )

    assert _missed(missed) == f"search {search} reads the account's basket or datasets"


@pytest.mark.parametrize(
    ("method", "path", "study"),
    [
        ("GET", "/eda/studies/STUDY_9", "STUDY_9"),
        ("POST", "/eda/studies/STUDY_2/entities/E/count", "STUDY_2"),
    ],
)
def test_a_read_of_a_user_study_is_a_miss(
    snapshot: Snapshot, method: str, path: str, study: str
) -> None:
    request = AnswerRequest(host=PLASMO, method=method, path=path, query=(), body=b"{}")

    missed = keyed.answer(request, CaseState("a"), snapshot)

    assert missed == Miss(reason=f"study {study} belongs to the recorded account")


def test_a_read_of_a_curated_study_is_answered(snapshot: Snapshot) -> None:
    request = AnswerRequest(
        host=PLASMO, method="GET", path="/eda/studies/STUDY_1", query=(), body=b""
    )

    held = _json(keyed.answer(request, CaseState("a"), snapshot))

    assert held == {"study": {"isUserStudy": False}}


@pytest.mark.parametrize(
    "path",
    [
        "/eda/studies/STUDY_1",
        f"/eda/users/{FAKE_USER_ID}/analyses/plasmodb/abc12",
        "/vdi/datasets/vdi9",
    ],
)
def test_a_named_id_outside_the_wdk_account_is_admitted(path: str) -> None:
    request = AnswerRequest(host=PLASMO, method="GET", path=path, query=(), body=b"")

    assert admitted(request, "state") is None


def test_a_basket_search_is_a_miss_in_the_one_search_node_home() -> None:
    search = "TranscriptRecordClasses_TranscriptRecordClassBySnapshotBasket"

    node = CaseState("a").search_node("transcript", search, {})

    assert node == Miss(
        reason=f"search {search} reads the account's basket or datasets"
    )


def _made(snapshot: Snapshot, case: CaseState, name: str) -> int:
    step = _step(snapshot, case, GO, GO_ONE, name)
    sent = {
        "name": name,
        "isPublic": False,
        "isSaved": False,
        "stepTree": {"stepId": step},
    }
    made = _object(_json(_send(snapshot, case, "POST", STRATEGIES, sent)))
    held = made["id"]
    assert isinstance(held, int)
    return held


def test_times_come_from_a_clock_that_ticks_on_every_write(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    first = _made(snapshot, case, "first")
    second = _made(snapshot, case, "second")
    _send(snapshot, case, "PATCH", f"{STRATEGIES}/{first}", {"name": "renamed"})

    one = _object(_json(_send(snapshot, case, "GET", f"{STRATEGIES}/{first}")))
    two = _object(_json(_send(snapshot, case, "GET", f"{STRATEGIES}/{second}")))
    step = _object(_json(_send(snapshot, case, "GET", f"{STEPS}/{STEP_ID_BASE}")))

    assert step["createdTime"] == "2026-01-01T00:00:01.000"
    assert step["lastRunTime"] == "2026-01-01T00:00:01.000"
    assert one["createdTime"] == "2026-01-01T00:00:02.000000"
    assert two["createdTime"] == "2026-01-01T00:00:04.000000"
    assert one["lastModified"] == "2026-01-01T00:00:05.000000"
    assert one["lastViewed"] == "2026-01-01T00:00:05.000"


def test_two_runs_of_one_case_read_the_same_times(snapshot: Snapshot) -> None:
    reads = []
    for _ in range(2):
        case = CaseState("a")
        made = _made(snapshot, case, "first")
        reads.append(_json(_send(snapshot, case, "GET", f"{STRATEGIES}/{made}")))

    assert reads[0] == reads[1]


def test_the_release_version_is_the_snapshots_build(tmp_path: Path) -> None:
    with Snapshot(_written(tmp_path, 73)) as snapshot:
        case = CaseState("a")
        made = _made(snapshot, case, "first")

        read = _object(_json(_send(snapshot, case, "GET", f"{STRATEGIES}/{made}")))
        listed = _json(_send(snapshot, case, "GET", STRATEGIES))

    assert read["releaseVersion"] == "73"
    assert isinstance(listed, list)
    assert [_object(item)["releaseVersion"] for item in listed] == ["73"]


def _refusals(tmp_path: Path, answers: list[tuple[int, bytes]]) -> Snapshot:
    store = WireStore(tmp_path / "wire")
    wire = Recorder(store)
    wire.add(
        "GET",
        f"{SERVICE}/record-types/transcript/searches/{GO}",
        response={"searchData": _object(RECORDED["definitions"])[GO]},
    )
    sent = {"searchName": GO, "searchConfig": {"parameters": GO_REFUSED}}
    for status, body in answers:
        wire.add_raw("POST", STEPS, sent, body, status)
    wire.cassette()
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)
    return Snapshot(tmp_path / "snap")


def _refused_create(snapshot: Snapshot) -> Answered | Miss:
    sent = {"searchName": GO, "searchConfig": {"parameters": GO_REFUSED}}
    with snapshot:
        return _send(snapshot, CaseState("a"), "POST", STEPS, sent)


def test_an_accepted_create_and_a_refusal_of_one_key_refuse_the_snapshot(
    tmp_path: Path,
) -> None:
    with pytest.raises(SnapshotRefusedError, match="accepted and refused"):
        _refusals(tmp_path, [(422, REFUSED), (200, b'{"id": 227426999}')])


def test_two_different_refusals_of_one_key_are_a_miss(tmp_path: Path) -> None:
    snapshot = _refusals(tmp_path, [(422, REFUSED), (400, b"bad")])

    assert _missed(_refused_create(snapshot)) == (
        f"the recorded refusals of transcript {GO} disagree"
    )


@pytest.mark.parametrize("status", [401, 403, 409])
def test_a_recorded_create_status_that_is_no_search_refusal_is_a_miss(
    tmp_path: Path, status: int
) -> None:
    snapshot = _refusals(tmp_path, [(status, b"no")])

    assert _missed(_refused_create(snapshot)) == (
        f"a recorded {status} for transcript {GO} is not a search refusal"
    )


@pytest.mark.parametrize("status", [400, 422])
def test_a_400_or_422_of_a_create_is_replayed(tmp_path: Path, status: int) -> None:
    snapshot = _refusals(tmp_path, [(status, REFUSED)])

    answered = _refused_create(snapshot)

    assert isinstance(answered, Answered)
    assert (answered.status, answered.body) == (status, REFUSED)


def test_one_refusal_of_a_key_is_replayed(tmp_path: Path) -> None:
    snapshot = _refusals(tmp_path, [(422, REFUSED), (422, REFUSED)])

    answered = _refused_create(snapshot)

    assert isinstance(answered, Answered)
    assert (answered.status, answered.body) == (422, REFUSED)


def test_a_search_that_takes_a_step_is_a_transform_in_both_homes(
    tmp_path: Path,
) -> None:
    store = WireStore(tmp_path / "wire")
    wire = Recorder(store)
    transform = "GenesByWeightFilter"
    wire.add(
        "GET",
        f"{SERVICE}/record-types/transcript/searches/{transform}",
        response={
            "searchData": {
                "urlSegment": transform,
                "displayName": "Weight",
                "shortDisplayName": "Weight",
                "parameters": [{"name": "gene_result", "type": "input-step"}],
            }
        },
    )
    wire.cassette()
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)
    sent = {"searchName": transform, "searchConfig": {"parameters": {"min": "1"}}}

    with Snapshot(tmp_path / "snap") as opened:
        missed = _send(opened, CaseState("a"), "POST", STEPS, sent)
        taking = opened.taking_a_step

    assert _missed(missed) == f"transform search {transform}"
    assert transform in taking


def _listed_ids(snapshot: Snapshot, case: CaseState) -> list[JSONValue]:
    listed = _json(_send(snapshot, case, "GET", STRATEGIES))
    assert isinstance(listed, list)
    return [_object(item)["strategyId"] for item in listed]


def test_a_member_step_edit_moves_its_strategy_to_the_head_of_the_list(
    snapshot: Snapshot,
) -> None:
    case = CaseState("a")
    first = _made(snapshot, case, "first")
    second = _made(snapshot, case, "second")
    root = case.strategies[first].root

    edited = _send(
        snapshot, case, "PUT", f"{STEPS}/{root}/search-config", {"parameters": GO_TWO}
    )

    assert _answered(edited).status == 204
    assert _listed_ids(snapshot, case) == [first, second]


def test_an_empty_strategy_patch_keeps_the_list_order(snapshot: Snapshot) -> None:
    case = CaseState("a")
    first = _made(snapshot, case, "first")
    second = _made(snapshot, case, "second")

    _send(snapshot, case, "PATCH", f"{STRATEGIES}/{first}", {})

    assert _listed_ids(snapshot, case) == [second, first]


def _seeds(snapshot: Snapshot) -> list[Exchange]:
    return [
        e
        for e in snapshot.state
        if (e.method == "POST" and e.path == STEPS and e.status == 200)
        and b"0044217" in e.request_bytes()
    ]


def test_a_write_seed_that_is_not_recorded_is_a_miss(snapshot: Snapshot) -> None:
    (created,) = _seeds(snapshot)
    case = CaseState("a")
    assert state.apply_seed(created, case, snapshot) is None
    made = _object(json.loads(snapshot.state.body(created) or b"{}"))["id"]
    deleted = Exchange.model_validate(
        {
            **created.model_dump(),
            "method": "DELETE",
            "path": f"{STEPS}/{made}",
            "body": None,
            "status": 204,
            "response": None,
        }
    )

    missed = state.apply_seed(deleted, case, snapshot)

    assert missed == Miss(reason="the seed is not in the snapshot's recordings")


def test_a_seed_answered_with_another_body_is_a_miss(
    snapshot: Snapshot, monkeypatch: pytest.MonkeyPatch
) -> None:
    (created,) = _seeds(snapshot)

    def other(request: AnswerRequest, case: CaseState, held: Snapshot) -> Answered:
        return Answered(status=200, body=b'{"id": 1, "extra": true}')

    monkeypatch.setattr(state, "answer", other)

    missed = state.apply_seed(created, CaseState("a"), snapshot)

    assert missed == Miss(
        reason="the seed answered another body than POST /users/{u}/steps recorded"
    )
