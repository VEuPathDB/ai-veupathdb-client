import json
from pathlib import Path

import pytest
from pydantic import BaseModel, ConfigDict, TypeAdapter
from tests.unit.wire.bench._wire import (
    PLASMO,
    SERVICE,
    SIGNALP,
    SIGNALP_VALUES,
    TM,
    TM_VALUES,
    TOXO,
    Recorder,
)

from veupathdb.json_types import JSONObject
from veupathdb.testing.wire import FAKE_USER_ID, WireStore
from veupathdb.testing.wire.__main__ import main
from veupathdb.testing.wire.bench.fill_plan import (
    LEAVES,
    OPERATORS,
    ORGANISMS,
    SETUP,
    LeafSpec,
    dry_run,
    pilot_plan,
    plan_cassettes,
    recorded_leaves,
)
from veupathdb.testing.wire.idmap import IdMap

PF = '["Plasmodium falciparum 3D7"]'
RECORDED = [
    LeafSpec(search=SIGNALP, parameters=SIGNALP_VALUES),
    LeafSpec(search=TM, parameters=TM_VALUES),
    LeafSpec(
        search="GenesByExportPrediction",
        parameters={"min_exportpred_score": "1.5", "organism": PF},
    ),
]
BOOLEAN = "boolean_question_TranscriptRecordClasses_TranscriptRecordClass"
_OBJECT: TypeAdapter[JSONObject] = TypeAdapter(JSONObject)


def _plan(root: Path, seed: int = 1) -> WireStore:
    return pilot_plan(root, seed, RECORDED, ORGANISMS)


class _Config(BaseModel):
    parameters: dict[str, str]


class _Sent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    searchName: str = ""
    searchConfig: _Config | None = None


def _bodies(store: WireStore, prefix: str) -> list[list[JSONObject]]:
    return [
        [_OBJECT.validate_json(e.body) if e.body else {} for e in cassette.exchanges]
        for cassette in plan_cassettes(store)
        if cassette.header.cassette.startswith(prefix)
    ]


def _sent(store: WireStore, prefix: str) -> list[list[_Sent]]:
    return [
        [_Sent.model_validate_json(e.body or "{}") for e in cassette.exchanges]
        for cassette in plan_cassettes(store)
        if cassette.header.cassette.startswith(prefix)
    ]


def test_the_same_seed_gives_the_same_sha(tmp_path: Path) -> None:
    first = dry_run(_plan(tmp_path / "a", 7))
    again = dry_run(_plan(tmp_path / "b", 7))
    other = dry_run(_plan(tmp_path / "c", 8))

    assert first.sha256 == again.sha256
    assert first.sha256 != other.sha256
    assert len(first.sha256) == 64


def test_every_template_cassette_passes_the_id_check(tmp_path: Path) -> None:
    store = _plan(tmp_path)
    cassettes = plan_cassettes(store)

    for cassette in cassettes:
        ids = IdMap(FAKE_USER_ID)
        for exchange in cassette.exchanges:
            path = ids.rewrite_path(exchange.path)
            body = ids.rewrite_body(exchange.body) if exchange.body else None
            ids.check(exchange.method, path, exchange.query, body)
            old = store.read_body(exchange.response) if exchange.response else b""
            ids.learn(exchange, old, old)
            if exchange.method == "DELETE":
                ids.forget(path)
        assert ids.live() == [
            minted for minted in ids.live() if minted[0] == "steps"
        ], cassette.header.cassette
    assert len(cassettes) == 2 + 4 + 32 + LEAVES + 50 + 50


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_the_totals_match_the_budget_table(tmp_path: Path, seed: int) -> None:
    totals = dry_run(_plan(tmp_path, seed))

    assert totals.classes["setup"] == 8
    assert totals.classes["universe"] == 4
    assert totals.classes["pairs"] == 160
    assert totals.classes["leaves"] == 50
    assert totals.classes["thresholds"] == 50
    assert 450 <= totals.classes["trees"] <= 650
    assert 720 <= totals.total <= 920
    assert totals.sites == {PLASMO: totals.total}
    assert sum(totals.classes.values()) == totals.total


def test_the_setup_reads_the_ortholog_definition_first(tmp_path: Path) -> None:
    first = plan_cassettes(_plan(tmp_path))[0]

    assert first.header.cassette == SETUP
    assert [(e.method, e.path, e.query) for e in first.exchanges] == [
        (
            "GET",
            f"{SERVICE}/record-types/transcript/searches/GenesByOrthologs",
            [("expandParams", "true")],
        )
    ]


def test_an_ortholog_pair_is_a_transform_over_one_organism(tmp_path: Path) -> None:
    pairs = _bodies(_plan(tmp_path), "bench/pairs/")
    first = plan_cassettes(_plan(tmp_path / "again"))
    paths = [
        e.path
        for c in first
        if c.header.cassette.startswith("bench/pairs/")
        for e in c.exchanges
    ][:5]
    user = f"{SERVICE}/users/{FAKE_USER_ID}"

    assert len(pairs) == 32
    assert paths == [
        f"{user}/steps",
        f"{user}/steps",
        f"{user}/strategies",
        f"{user}/steps/2/reports/attributesTabular",
        f"{user}/strategies/1",
    ]
    sent = {
        (
            json.dumps(cassette[0]["searchConfig"]),
            json.dumps(cassette[1]["searchConfig"]),
        )
        for cassette in pairs
    }
    assert len(sent) == 32
    leaf, transform, strategy, read, _ = pairs[0]
    assert leaf["searchName"] == "GenesByTaxon"
    assert transform["searchName"] == "GenesByOrthologs"
    assert transform["searchConfig"] == {
        "parameters": {
            "gene_result": "",
            "organism": json.dumps([ORGANISMS[0]]),
            "isSyntenic": "yes",
        }
    }
    assert strategy["stepTree"] == {"stepId": 2, "primaryInput": {"stepId": 1}}
    assert read == {
        "reportConfig": {
            "attributes": ["gene_source_id", "source_id", "project_id", "orthologs"],
            "includeHeader": True,
            "attachmentType": "text",
        }
    }


def _leaf_keys(store: WireStore) -> list[str]:
    return [
        json.dumps(
            [
                cassette.exchanges[0].path.split("/")[-3],
                sent.searchConfig.parameters if sent.searchConfig else {},
            ]
        )
        for cassette in plan_cassettes(store)
        if cassette.header.cassette.startswith("bench/leaves/")
        for sent in [_Sent.model_validate_json(cassette.exchanges[0].body or "{}")]
    ]


def test_the_leaves_read_every_organism_and_the_recordings(tmp_path: Path) -> None:
    store = _plan(tmp_path)
    keys = _leaf_keys(store)
    reports = _bodies(store, "bench/leaves/")
    paths = [
        cassette.exchanges[0].path
        for cassette in plan_cassettes(store)
        if cassette.header.cassette.startswith("bench/leaves/")
    ]

    assert len(keys) == LEAVES
    assert len(set(keys)) == LEAVES
    for organism in ORGANISMS:
        assert (
            json.dumps(["GenesByTaxon", {"organism": json.dumps([organism])}]) in keys
        )
    for recorded in RECORDED:
        assert json.dumps([recorded.search, recorded.parameters]) in keys
    assert all(r[0]["reportConfig"] == {"attributes": ["primary_key"]} for r in reports)
    assert all(
        p.startswith(f"{SERVICE}/record-types/transcript/searches/")
        and p.endswith("/reports/standard")
        for p in paths
    )


def test_the_thresholds_draw_both_searches_on_every_organism(tmp_path: Path) -> None:
    paths = [
        cassette.exchanges[0].path
        for cassette in plan_cassettes(_plan(tmp_path))
        if cassette.header.cassette.startswith("bench/thresholds/")
    ]
    sent = _sent(_plan(tmp_path / "again"), "bench/thresholds/")
    organisms = {
        c[0].searchConfig.parameters["organism"] for c in sent if c[0].searchConfig
    }

    assert len(paths) == 50
    assert {p.split("/")[-3] for p in paths} == {TM, "GenesByExonCount"}
    assert organisms == {json.dumps([o]) for o in ORGANISMS}


def test_the_trees_draw_every_operator_and_fifteen_transforms(tmp_path: Path) -> None:
    trees = _sent(_plan(tmp_path), "bench/trees/")
    operators = {
        s.searchConfig.parameters["bq_operator"]
        for tree in trees
        for s in tree
        if s.searchName == BOOLEAN and s.searchConfig
    }
    transforms = [
        [
            s.searchConfig.parameters["isSyntenic"]
            for s in tree
            if s.searchName == "GenesByOrthologs" and s.searchConfig
        ]
        for tree in trees
    ]
    leaves = {
        json.dumps([s.searchName, s.searchConfig.parameters if s.searchConfig else {}])
        for tree in trees
        for s in tree
        if s.searchName not in {"", BOOLEAN, "GenesByOrthologs"}
    }

    assert len(trees) == 50
    assert operators == set(OPERATORS)
    assert [len(t) for t in transforms].count(1) == 15
    assert [len(t) for t in transforms].count(0) == 35
    assert sorted(t[0] for t in transforms if t) == ["no"] * 7 + ["yes"] * 8
    assert leaves <= set(_leaf_keys(_plan(tmp_path / "again")))


def test_the_recorded_leaves_are_the_pf3d7_transcript_reports(tmp_path: Path) -> None:
    store = WireStore(tmp_path)
    wire = Recorder(store)
    search = f"{SERVICE}/record-types/transcript/searches"
    report = {"pagination": {"offset": 0, "numRecords": 0}}
    for values in (SIGNALP_VALUES, SIGNALP_VALUES):
        wire.add(
            "POST",
            f"{search}/{SIGNALP}/reports/standard",
            {"searchConfig": {"parameters": values}, "reportConfig": report},
            {},
        )
    wire.add(
        "POST",
        f"{search}/{TM}/reports/standard",
        {
            "searchConfig": {
                "parameters": {**TM_VALUES, "organism": '["Plasmodium vivax P01"]'}
            },
            "reportConfig": report,
        },
        {},
    )
    wire.add(
        "POST",
        f"{search}/GeneByLocusTag/reports/standard",
        {
            "searchConfig": {"parameters": {"ds_gene_ids": "202375190"}},
            "reportConfig": report,
        },
        {},
    )
    wire.add(
        "POST",
        f"{SERVICE}/record-types/gene/searches/GenesByTaxonGene/reports/standard",
        {"searchConfig": {"parameters": {"organism": PF}}, "reportConfig": report},
        {},
    )
    wire.add(
        "POST",
        f"{search}/{TM}/reports/standard",
        {"searchConfig": {"parameters": TM_VALUES}, "reportConfig": report},
        {},
        status=500,
    )
    wire.cassette()
    toxo = Recorder(store, TOXO)
    toxo.add(
        "POST",
        f"/toxo.qa/service/record-types/transcript/searches/{TM}/reports/standard",
        {"searchConfig": {"parameters": TM_VALUES}, "reportConfig": report},
        {},
    )
    toxo.cassette("t/toxo")

    found = recorded_leaves(store, PLASMO, ORGANISMS[0])

    assert found == [LeafSpec(search=SIGNALP, parameters=SIGNALP_VALUES)]


def test_the_plan_command_writes_and_dry_runs_a_plan(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    wire = WireStore(tmp_path / "wire")
    recorder = Recorder(wire)
    search = f"{SERVICE}/record-types/transcript/searches"
    for leaf in RECORDED:
        recorder.add(
            "POST",
            f"{search}/{leaf.search}/reports/standard",
            {"searchConfig": {"parameters": leaf.parameters}, "reportConfig": {}},
            {},
        )
    recorder.cassette()
    plan = tmp_path / "plan"

    main(["bench-plan", f"--out={plan}", "--seed=4", f"--wire={wire.root}"])
    written = capsys.readouterr().out
    main(["bench-plan", f"--dry-run={plan}"])
    checked = capsys.readouterr().out

    totals = dry_run(WireStore(plan))
    assert written == checked == f"{totals.line()}\n"
    assert totals.sha256 == dry_run(_plan(tmp_path / "same", 4)).sha256
