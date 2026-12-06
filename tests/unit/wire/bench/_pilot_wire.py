import json
from collections.abc import Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Json
from tests.unit.wire.bench._plans import EXPORT
from tests.unit.wire.bench._wire import SIGNALP, SIGNALP_VALUES, TM, report

from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.bench.fill import FillLeft, write_left
from veupathdb.testing.wire.bench.fill_plan import (
    ORGANISMS,
    PAIR_ATTRIBUTES,
    TAXON,
    UNIVERSE_ATTRIBUTES,
    Draws,
    LeafSpec,
    PlannedBoolean,
    PlannedLeaf,
    PlannedNode,
    PlannedOrthologs,
    plan_pairs,
    plan_searches,
    plan_setup,
    plan_trees,
    plan_universes,
)
from veupathdb.testing.wire.bench.plan import PlanInputs, write_inputs
from veupathdb.testing.wire.bench.wdk_bodies import ORTHOLOGS
from veupathdb.testing.wire.models import Cassette, Exchange

PF = ORGANISMS[0]
PV = ORGANISMS[1]
A1 = ("PF3D7_0100100", "PF3D7_0100100.1")
A2 = ("PF3D7_0100100", "PF3D7_0100100.2")
B1 = ("PF3D7_0100200", "PF3D7_0100200.1")
C1 = ("PF3D7_0100300", "PF3D7_0100300.1")
D1 = ("PF3D7_0100400", "PF3D7_0100400.1")
VA = ("PVP01_0100100", "PVP01_0100100.1")
VB = ("PVP01_0100200", "PVP01_0100200.1")

SIGNALP_LEAF = LeafSpec(search=SIGNALP, parameters=SIGNALP_VALUES)
EXPORT_LEAF = LeafSpec(
    search=EXPORT,
    parameters={"min_exportpred_score": "1.5", "organism": json.dumps([PF])},
)
TM_SAMPLE = LeafSpec(
    search=TM,
    parameters={"max_tm": "3", "min_tm": "1", "organism": json.dumps([PF])},
)
LEAF_RECORDS: dict[str, list[tuple[str, str]]] = {
    SIGNALP_LEAF.key(): [A1, A2, B1],
    EXPORT_LEAF.key(): [B1, C1],
    TM_SAMPLE.key(): [A1, C1],
}
SEARCHES: dict[str, list[str]] = {
    SIGNALP: sorted(SIGNALP_VALUES),
    EXPORT: sorted(EXPORT_LEAF.parameters),
    TM: sorted(TM_SAMPLE.parameters),
    TAXON: ["organism"],
    ORTHOLOGS: ["gene_result", "organism", "isSyntenic"],
}
UNIVERSES: dict[str, list[tuple[tuple[str, str], str, str, str]]] = {
    PF: [
        (A1, "2", "3", "4"),
        (A2, "5", "4", "4"),
        (B1, "N/A", "1", "1"),
        (C1, "1", "2", "2"),
        (D1, "0", "1", "1"),
    ],
    PV: [(VA, "1", "1", "1"), (VB, "2", "1", "1")],
}
ALIAS_COLUMNS = ("Gene ID", "Name/ID/Alias", "Type", "Source")
ALIASES: dict[str, list[tuple[str, str]]] = {
    PF: [(A1[0], "PFA_OLD"), (C1[0], "SHARED"), (D1[0], "SHARED")],
    PV: [],
}
CUT = "P" * 4000
PAIRS: dict[tuple[str, str, str], list[tuple[tuple[str, str], str]]] = {
    (PF, PF, "yes"): [(A1, A1[0]), (A2, A1[0]), (B1, B1[0]), (C1, f"{C1[0]},{D1[0]}")],
    (PF, PF, "no"): [(A1, A1[0]), (A2, A1[0]), (B1, B1[0]), (C1, C1[0]), (D1, D1[0])],
    (PF, PV, "yes"): [(VA, CUT)],
    (PF, PV, "no"): [(VA, f"{A1[0]},{B1[0]}"), (VB, C1[0])],
    (PV, PF, "yes"): [(A1, VA[0])],
    (PV, PF, "no"): [(A1, VA[0])],
    (PV, PV, "yes"): [(VA, VA[0]), (VB, VB[0])],
    (PV, PV, "no"): [(VA, VA[0]), (VB, VB[0])],
}


class PilotTree(BaseModel):
    model_config = ConfigDict(frozen=True)

    node: PlannedNode
    recorded: list[tuple[str, str]]
    offset: int
    sorting: list[dict[str, str]] = []


EQUAL = PilotTree(
    node=PlannedBoolean(
        operator="UNION",
        left=PlannedLeaf(leaf=SIGNALP_LEAF),
        right=PlannedLeaf(leaf=EXPORT_LEAF),
    ),
    recorded=[A1, A2, B1, C1],
    offset=1,
)
DIFFERING = PilotTree(
    node=PlannedBoolean(
        operator="INTERSECT",
        left=PlannedLeaf(leaf=SIGNALP_LEAF),
        right=PlannedLeaf(leaf=EXPORT_LEAF),
    ),
    recorded=[C1, B1],
    offset=1,
)
PAIRED = PilotTree(
    node=PlannedOrthologs(
        input=PlannedLeaf(leaf=SIGNALP_LEAF), organism=PV, syntenic="no"
    ),
    recorded=[VA],
    offset=0,
)
OVER_A_CUT = PilotTree(
    node=PlannedOrthologs(
        input=PlannedLeaf(leaf=EXPORT_LEAF), organism=PV, syntenic="yes"
    ),
    recorded=[VB],
    offset=0,
)


class _Sent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    parameters: dict[str, str]


class _Step(BaseModel):
    model_config = ConfigDict(extra="ignore")

    searchName: str
    searchConfig: _Sent


class _Pagination(BaseModel):
    model_config = ConfigDict(extra="ignore")

    offset: int
    numRecords: int


class _PageConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    pagination: _Pagination | None = None


class _Read(BaseModel):
    model_config = ConfigDict(extra="ignore")

    reportConfig: _PageConfig


class _Organisms(BaseModel):
    model_config = ConfigDict(extra="ignore")

    organism: Json[list[str]]
    isSyntenic: str = ""


class _Searched(BaseModel):
    model_config = ConfigDict(extra="ignore")

    searchConfig: _Sent


def _tabular(columns: Sequence[str], rows: list[list[str]]) -> bytes:
    lines = ["\t".join(columns), *("\t".join(row) for row in rows)]
    return "\n".join(lines).encode()


def _universe(exchange: Exchange) -> bytes:
    sent = _Searched.model_validate_json(exchange.request_bytes()).searchConfig
    (organism,) = _Organisms.model_validate(sent.parameters).organism
    rows = [
        [
            {
                "gene_source_id": gene,
                "source_id": transcript,
                "project_id": "PlasmoDB",
                "organism": organism,
                "tm_count": tm,
                "exon_count": exons,
                "gene_exon_count": gene_exons,
                "transcript_length": "1200",
            }.get(name, "N/A")
            for name in UNIVERSE_ATTRIBUTES
        ]
        for (gene, transcript), tm, exons, gene_exons in UNIVERSES[organism]
    ]
    return _tabular(UNIVERSE_ATTRIBUTES, rows)


def _aliases(exchange: Exchange) -> bytes:
    sent = _Searched.model_validate_json(exchange.request_bytes()).searchConfig
    (organism,) = _Organisms.model_validate(sent.parameters).organism
    rows = [
        [gene, alias, "previous ID", "PlasmoDB"] for gene, alias in ALIASES[organism]
    ]
    return _tabular(ALIAS_COLUMNS, rows)


def _universal(exchange: Exchange) -> bytes:
    if exchange.path.endswith("/reports/tableTabular"):
        return _aliases(exchange)
    return _universe(exchange)


def _pair(steps: list[_Step]) -> bytes:
    source, target = (
        _Organisms.model_validate(s.searchConfig.parameters) for s in steps
    )
    pair = (source.organism[0], target.organism[0], target.isSyntenic)
    rows = [
        [gene, transcript, "PlasmoDB", genes]
        for (gene, transcript), genes in PAIRS[pair]
    ]
    return _tabular(PAIR_ATTRIBUTES, rows)


def _searched(exchange: Exchange) -> bytes:
    search = exchange.path.split("/")[-3]
    sent = _Searched.model_validate_json(exchange.request_bytes()).searchConfig
    records = LEAF_RECORDS[LeafSpec(search=search, parameters=sent.parameters).key()]
    return _whole(records)


def _whole(records: list[tuple[str, str]]) -> bytes:
    genes = len({gene for gene, _ in records})
    return json.dumps(report(records, len(records), genes)).encode()


def _tree_read(tree: PilotTree, exchange: Exchange) -> tuple[Exchange, bytes]:
    pagination = _Read.model_validate_json(
        exchange.request_bytes()
    ).reportConfig.pagination
    if pagination is None:
        return exchange, _whole(tree.recorded)
    end = tree.offset + pagination.numRecords
    records = tree.recorded[tree.offset : end]
    genes = len({gene for gene, _ in tree.recorded})
    body = report(records, len(tree.recorded), genes)
    sent = {
        "reportConfig": {
            "attributes": ["primary_key"],
            "pagination": {"offset": tree.offset, "numRecords": pagination.numRecords},
            "sorting": tree.sorting,
        }
    }
    return exchange.model_copy(update={"body": json.dumps(sent)}), json.dumps(
        body
    ).encode()


def _definition(exchange: Exchange) -> bytes:
    search = exchange.path.split("/")[-1]
    parameters = [
        {"name": name, "type": "input-step" if name == "gene_result" else "string"}
        for name in SEARCHES[search]
    ]
    return json.dumps(
        {
            "searchData": {
                "urlSegment": search,
                "paramNames": SEARCHES[search],
                "parameters": parameters,
            }
        }
    ).encode()


def _answered(
    cassette: Cassette, exchange: Exchange, trees: Sequence[PilotTree]
) -> tuple[Exchange, bytes | None]:
    name = cassette.header.cassette
    kind = name.split("/")[1]
    if exchange.method == "GET":
        return exchange, _definition(exchange)
    if exchange.method != "POST" or not exchange.path.endswith(
        ("/reports/standard", "/reports/attributesTabular", "/reports/tableTabular")
    ):
        return exchange, None
    match kind:
        case "universe":
            return exchange, _universal(exchange)
        case "pairs":
            steps = [
                _Step.model_validate_json(e.request_bytes())
                for e in cassette.exchanges
                if e.path.endswith("/steps")
            ]
            return exchange, _pair(steps)
        case "trees":
            return _tree_read(trees[int(name.split("/")[-1])], exchange)
        case _:
            return exchange, _searched(exchange)


def _copied(
    plan: WireStore, out: WireStore, cassette: Cassette, trees: Sequence[PilotTree]
) -> Cassette:
    exchanges: list[Exchange] = []
    for exchange in cassette.exchanges:
        sent, answer = _answered(cassette, exchange, trees)
        if answer is None and exchange.response is not None:
            answer = plan.read_body(exchange.response)
        response = None if answer is None else out.put_body(answer)
        exchanges.append(sent.model_copy(update={"response": response}))
    return cassette.model_copy(update={"exchanges": exchanges})


def pilot_store(
    root: Path,
    trees: Sequence[PilotTree],
    left: FillLeft | None = None,
    dropped: Sequence[str] = (),
) -> WireStore:
    plan = WireStore(root / "plan")
    inputs = PlanInputs(seed=1, organisms=[PF, PV], searches=SEARCHES)
    write_inputs(plan, inputs)
    plan_setup(plan, inputs)
    plan_universes(plan, inputs)
    plan_pairs(plan, inputs)
    plan_searches(plan, inputs, "leaves", [SIGNALP_LEAF, EXPORT_LEAF])
    plan_searches(plan, inputs, "thresholds", [TM_SAMPLE])
    plan_trees(plan, inputs, Draws(1), [tree.node for tree in trees])
    out = WireStore(root / "filled")
    for cassette in plan.cassettes():
        if not any(cassette.header.cassette.startswith(d) for d in dropped):
            out.write_cassette(_copied(plan, out, cassette, trees))
    if left is not None:
        out.write_manifest()
        write_left(out, left)
    return out
