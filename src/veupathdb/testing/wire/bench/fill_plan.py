from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from veupathdb.json_types import JSONObject, JSONValue
from veupathdb.testing.wire.key import FAKE_USER_ID
from veupathdb.testing.wire.models import Cassette, CassetteHeader, Exchange, Method
from veupathdb.testing.wire.store import WireStore

HOST = "qa.plasmodb.org"
SERVICE = "/plasmo.qa/service"
ORGANISMS: tuple[str, ...] = (
    "Plasmodium falciparum 3D7",
    "Plasmodium vivax P01",
    "Plasmodium berghei ANKA",
    "Plasmodium knowlesi strain H",
)
OPERATORS = ("UNION", "INTERSECT", "MINUS", "RMINUS", "LONLY", "RONLY")
CLASSES: tuple[str, ...] = (
    "setup",
    "universe",
    "pairs",
    "leaves",
    "thresholds",
    "trees",
)
SETUP = "bench/setup/0-orthologs"
ORTHOLOGS = "GenesByOrthologs"
TAXON = "GenesByTaxon"
LEAVES = 50
THRESHOLDS = 50
TREES = 50
TRANSFORM_TREES = 15
SESSION_REQUESTS = 4
UNIVERSE_ATTRIBUTES = (
    "gene_source_id",
    "source_id",
    "project_id",
    "organism",
    "tm_count",
    "exon_count",
    "gene_exon_count",
)
PAIR_ATTRIBUTES = ("gene_source_id", "source_id", "project_id", "orthologs")

_PLAN = "plan.json"
_TM = "GenesByTransmembraneDomains"
_EXONS = "GenesByExonCount"
_DEFINITIONS = (TAXON, _TM, _EXONS)
_RECORD_CLASS = "TranscriptRecordClasses_TranscriptRecordClass"
_BOOLEAN = f"boolean_question_{_RECORD_CLASS}"
_SEARCHES = "/record-types/transcript/searches"
_EXPANDED = (("expandParams", "true"),)
_IDS: JSONObject = {"attributes": ["primary_key"]}
_RECORDED_AT = datetime(2026, 12, 6, tzinfo=UTC)
_REPORT = re.compile(
    r"^/[^/]+/service/record-types/transcript/searches/([^/]+)/reports/standard$"
)
_PAGE_OFFSETS = 200
_PAGE_SIZE = 25
_ATTEMPTS = 100_000
_OK = 200
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_TERMS: TypeAdapter[list[str]] = TypeAdapter(list[str])


class Draws:
    def __init__(self, seed: int) -> None:
        self._seed = seed
        self._drawn = 0

    def below(self, bound: int) -> int:
        self._drawn += 1
        digest = hashlib.sha256(f"{self._seed}:{self._drawn}".encode()).digest()
        return int.from_bytes(digest[:8]) % bound

    def pick[T](self, items: Sequence[T]) -> T:
        return items[self.below(len(items))]

    def sample(self, count: int, bound: int) -> list[int]:
        pool = list(range(bound))
        for at in range(count):
            other = at + self.below(bound - at)
            pool[at], pool[other] = pool[other], pool[at]
        return pool[:count]


class LeafSpec(BaseModel):
    model_config = ConfigDict(frozen=True)

    search: str
    parameters: dict[str, str]

    def key(self) -> str:
        return json.dumps([self.search, sorted(self.parameters.items())])


class PlannedLeaf(BaseModel):
    model_config = ConfigDict(frozen=True)

    leaf: LeafSpec


class PlannedBoolean(BaseModel):
    model_config = ConfigDict(frozen=True)

    operator: str
    left: PlannedNode
    right: PlannedNode


class PlannedOrthologs(BaseModel):
    model_config = ConfigDict(frozen=True)

    input: PlannedNode
    organism: str
    syntenic: Literal["yes", "no"]


type PlannedNode = PlannedLeaf | PlannedBoolean | PlannedOrthologs

PlannedBoolean.model_rebuild()
PlannedOrthologs.model_rebuild()


class PlanInputs(BaseModel):
    model_config = ConfigDict(frozen=True)

    seed: int
    host: str = HOST
    service: str = SERVICE
    organisms: list[str]

    def base_url(self) -> str:
        return f"https://{self.host}{self.service}"


class PlanTotals(BaseModel):
    model_config = ConfigDict(frozen=True)

    classes: dict[str, int]
    sites: dict[str, int]
    total: int
    sha256: str

    def line(self) -> str:
        classes = " ".join(f"{name}={count}" for name, count in self.classes.items())
        sites = " ".join(f"{host}={count}" for host, count in self.sites.items())
        return f"{classes}; {sites}; total={self.total}; sha256={self.sha256}"


class _SentConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    parameters: dict[str, str] = Field(default_factory=dict)


class _SearchReport(BaseModel):
    model_config = ConfigDict(extra="ignore")

    searchConfig: _SentConfig


def _organism_values(value: str) -> list[str] | None:
    try:
        return _TERMS.validate_json(value)
    except ValidationError:
        return None


def _scoped(parameters: dict[str, str], organism: str) -> bool:
    named = [v for name, v in parameters.items() if "organism" in name.lower()]
    return bool(named) and all(_organism_values(v) == [organism] for v in named)


def _recorded(exchange: Exchange, host: str, organism: str) -> LeafSpec | None:
    found = _REPORT.fullmatch(exchange.path)
    if found is None or exchange.host != host or exchange.method != "POST":
        return None
    if exchange.status != _OK or exchange.body is None:
        return None
    try:
        sent = _SearchReport.model_validate_json(exchange.body)
    except ValidationError:
        return None
    parameters = sent.searchConfig.parameters
    if not _scoped(parameters, organism):
        return None
    return LeafSpec(search=found[1], parameters=parameters)


def recorded_leaves(store: WireStore, host: str, organism: str) -> list[LeafSpec]:
    found: dict[str, LeafSpec] = {}
    for cassette in store.cassettes():
        for exchange in cassette.exchanges:
            leaf = _recorded(exchange, host, organism)
            if leaf is not None:
                found.setdefault(leaf.key(), leaf)
    return [found[key] for key in sorted(found)]


def _organism(organism: str) -> str:
    return json.dumps([organism])


def _taxon(organism: str) -> LeafSpec:
    return LeafSpec(search=TAXON, parameters={"organism": _organism(organism)})


def _redrawn(draws: Draws, value: str) -> str:
    whole, _, _ = value.partition(".")
    bound = 2 * int(whole) + 11
    if value.isdigit():
        return str(draws.below(bound))
    return f"{draws.below(10 * bound) / 10:.1f}"


def _variant(draws: Draws, recorded: Sequence[LeafSpec]) -> LeafSpec:
    base = draws.pick(recorded)
    seen: dict[str, set[str]] = {}
    for leaf in recorded:
        if leaf.search == base.search:
            for name, value in leaf.parameters.items():
                seen.setdefault(name, set()).add(value)
    parameters = {
        name: draws.pick(sorted(seen[name])) for name in sorted(base.parameters)
    }
    numbers = [n for n, value in parameters.items() if _NUMBER.fullmatch(value)]
    if numbers and draws.below(2):
        name = draws.pick(numbers)
        parameters[name] = _redrawn(draws, parameters[name])
    return LeafSpec(search=base.search, parameters=parameters)


def pilot_leaves(
    draws: Draws, recorded: Sequence[LeafSpec], organisms: Sequence[str]
) -> list[LeafSpec]:
    leaves: dict[str, LeafSpec] = {}
    for leaf in [*(_taxon(o) for o in organisms), *recorded]:
        leaves.setdefault(leaf.key(), leaf)
    for _ in range(_ATTEMPTS):
        if len(leaves) >= LEAVES:
            break
        leaf = _variant(draws, recorded)
        leaves.setdefault(leaf.key(), leaf)
    if len(leaves) < LEAVES:
        message = f"the recordings give {len(leaves)} distinct leaves, not {LEAVES}"
        raise ValueError(message)
    return list(leaves.values())[:LEAVES]


def threshold_samples(draws: Draws, organisms: Sequence[str]) -> list[LeafSpec]:
    samples: list[LeafSpec] = []
    for at in range(THRESHOLDS):
        organism = _organism(organisms[(at // 2) % len(organisms)])
        low = draws.below(6)
        high = low + draws.below(11)
        if at % 2:
            samples.append(
                LeafSpec(
                    search=_EXONS,
                    parameters={
                        "num_exons_gte": str(low + 1),
                        "num_exons_lte": str(high + 1),
                        "organism": organism,
                        "scope": draws.pick(("Gene", "Transcript")),
                    },
                )
            )
        else:
            samples.append(
                LeafSpec(
                    search=_TM,
                    parameters={
                        "max_tm": str(high),
                        "min_tm": str(low),
                        "organism": organism,
                    },
                )
            )
    return samples


def _shape(draws: Draws, depth: int, leaves: Sequence[LeafSpec]) -> PlannedNode:
    if depth == 0:
        return PlannedLeaf(leaf=draws.pick(leaves))
    deep = _shape(draws, depth - 1, leaves)
    other = _shape(draws, draws.below(depth), leaves)
    left, right = (deep, other) if draws.below(2) else (other, deep)
    return PlannedBoolean(operator=draws.pick(OPERATORS), left=left, right=right)


def _nodes(node: PlannedNode) -> list[PlannedNode]:
    match node:
        case PlannedBoolean(left=left, right=right):
            return [node, *_nodes(left), *_nodes(right)]
        case PlannedOrthologs(input=inner):
            return [node, *_nodes(inner)]
        case PlannedLeaf():
            return [node]


def _replaced(node: PlannedNode, chosen: PlannedNode, made: PlannedNode) -> PlannedNode:
    if node is chosen:
        return made
    match node:
        case PlannedBoolean(left=left, right=right):
            return node.model_copy(
                update={
                    "left": _replaced(left, chosen, made),
                    "right": _replaced(right, chosen, made),
                }
            )
        case _:
            return node


def pilot_trees(
    draws: Draws, leaves: Sequence[LeafSpec], organisms: Sequence[str]
) -> list[PlannedNode]:
    transformed = draws.sample(TRANSFORM_TREES, TREES)
    syntenic = set(transformed[: (TRANSFORM_TREES + 1) // 2])
    trees: list[PlannedNode] = []
    for at in range(TREES):
        tree = _shape(draws, 1 + draws.below(3), leaves)
        if at in transformed:
            chosen = draws.pick(_nodes(tree))
            made = PlannedOrthologs(
                input=chosen,
                organism=draws.pick(organisms),
                syntenic="yes" if at in syntenic else "no",
            )
            tree = _replaced(tree, chosen, made)
        trees.append(tree)
    return trees


class _Template:
    def __init__(self, store: WireStore, inputs: PlanInputs) -> None:
        self.store = store
        self.inputs = inputs
        self.user = f"/users/{FAKE_USER_ID}"
        self.exchanges: list[Exchange] = []
        self._writes = 0
        self._steps = 0

    def add(
        self,
        method: Method,
        path: str,
        body: JSONValue = None,
        minted: int | None = None,
        query: Sequence[tuple[str, str]] = (),
    ) -> None:
        exchange = Exchange(
            seq=len(self.exchanges),
            host=self.inputs.host,
            method=method,
            path=f"{self.inputs.service}{path}",
            query=list(query),
            body=None if body is None else json.dumps(body, separators=(",", ":")),
            credential="registered",
            epoch=self._writes,
            status=204 if method == "DELETE" else 200,
            response=None
            if minted is None
            else self.store.put_body(json.dumps({"id": minted}).encode()),
        )
        self._writes += exchange.is_write()
        self.exchanges.append(exchange)

    def step(self, search: str, parameters: dict[str, str]) -> int:
        self._steps += 1
        body: JSONObject = {
            "searchName": search,
            "searchConfig": {"parameters": dict(parameters)},
        }
        self.add("POST", f"{self.user}/steps", body, self._steps)
        return self._steps

    def report(self, leaf: LeafSpec, reporter: str, config: JSONObject) -> None:
        body: JSONObject = {
            "searchConfig": {"parameters": dict(leaf.parameters)},
            "reportConfig": config,
        }
        self.add("POST", f"{_SEARCHES}/{leaf.search}/reports/{reporter}", body)

    def strategy(self, name: str, tree: JSONObject) -> None:
        body: JSONObject = {
            "name": name,
            "isSaved": False,
            "isPublic": False,
            "stepTree": tree,
        }
        self.add("POST", f"{self.user}/strategies", body, 1)

    def write(self, cassette: str) -> None:
        self.store.write_cassette(
            Cassette(
                header=CassetteHeader(cassette=cassette, recorded_at=_RECORDED_AT),
                exchanges=self.exchanges,
            )
        )


def _orthologs(organism: str, syntenic: str) -> dict[str, str]:
    return {"gene_result": "", "organism": _organism(organism), "isSyntenic": syntenic}


def _emit(template: _Template, node: PlannedNode) -> JSONObject:
    match node:
        case PlannedLeaf(leaf=leaf):
            return {"stepId": template.step(leaf.search, leaf.parameters)}
        case PlannedBoolean(operator=operator, left=left, right=right):
            primary, secondary = _emit(template, left), _emit(template, right)
            parameters = {
                f"bq_left_op_{_RECORD_CLASS}": "",
                f"bq_right_op_{_RECORD_CLASS}": "",
                "bq_operator": operator,
            }
            step = template.step(_BOOLEAN, parameters)
            return {
                "stepId": step,
                "primaryInput": primary,
                "secondaryInput": secondary,
            }
        case PlannedOrthologs(input=inner, organism=organism, syntenic=syntenic):
            primary = _emit(template, inner)
            step = template.step(ORTHOLOGS, _orthologs(organism, syntenic))
            return {"stepId": step, "primaryInput": primary}


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()


def _setup(store: WireStore, inputs: PlanInputs) -> None:
    first = _Template(store, inputs)
    first.add("GET", f"{_SEARCHES}/{ORTHOLOGS}", query=_EXPANDED)
    first.write(SETUP)
    rest = _Template(store, inputs)
    for search in _DEFINITIONS:
        rest.add("GET", f"{_SEARCHES}/{search}", query=_EXPANDED)
    rest.write("bench/setup/1-definitions")


def _universes(store: WireStore, inputs: PlanInputs) -> None:
    config: JSONObject = {
        "attributes": list(UNIVERSE_ATTRIBUTES),
        "includeHeader": True,
        "attachmentType": "text",
    }
    for at, organism in enumerate(inputs.organisms):
        template = _Template(store, inputs)
        template.report(_taxon(organism), "attributesTabular", config)
        template.write(f"bench/universe/{at}-{_slug(organism)}")


def _pairs(store: WireStore, inputs: PlanInputs) -> None:
    config: JSONObject = {
        "reportConfig": {
            "attributes": list(PAIR_ATTRIBUTES),
            "includeHeader": True,
            "attachmentType": "text",
        }
    }
    pairs = [
        (source, target, syntenic)
        for source in inputs.organisms
        for target in inputs.organisms
        for syntenic in ("yes", "no")
    ]
    for at, (source, target, syntenic) in enumerate(pairs):
        name = f"{at:02d}-{_slug(source)}--{_slug(target)}--{syntenic}"
        template = _Template(store, inputs)
        leaf = template.step(TAXON, _taxon(source).parameters)
        root = template.step(ORTHOLOGS, _orthologs(target, syntenic))
        tree: JSONObject = {"stepId": root, "primaryInput": {"stepId": leaf}}
        template.strategy(f"bench pair {name}", tree)
        path = f"{template.user}/steps/{root}/reports/attributesTabular"
        template.add("POST", path, config)
        template.add("DELETE", f"{template.user}/strategies/1")
        template.write(f"bench/pairs/{name}")


def _searches(
    store: WireStore, inputs: PlanInputs, kind: str, leaves: Sequence[LeafSpec]
) -> None:
    for at, leaf in enumerate(leaves):
        template = _Template(store, inputs)
        template.report(leaf, "standard", dict(_IDS))
        template.write(f"bench/{kind}/{at:03d}")


def _trees(
    store: WireStore, inputs: PlanInputs, draws: Draws, trees: Sequence[PlannedNode]
) -> None:
    for at, tree in enumerate(trees):
        template = _Template(store, inputs)
        root = _emit(template, tree)
        template.strategy(f"bench tree {at:03d}", root)
        report = f"{template.user}/steps/{root['stepId']}/reports/standard"
        template.add("POST", report, {"reportConfig": dict(_IDS)})
        page: JSONObject = {
            **_IDS,
            "pagination": {
                "offset": draws.below(_PAGE_OFFSETS),
                "numRecords": _PAGE_SIZE,
            },
        }
        template.add("POST", report, {"reportConfig": page})
        template.add("DELETE", f"{template.user}/strategies/1")
        template.write(f"bench/trees/{at:03d}")


def pilot_plan(
    out: Path,
    seed: int,
    recorded: Sequence[LeafSpec],
    organisms: Sequence[str] = ORGANISMS,
) -> WireStore:
    store = WireStore(out)
    inputs = PlanInputs(seed=seed, organisms=list(organisms))
    write_inputs(store, inputs)
    draws = Draws(seed)
    leaves = pilot_leaves(draws, sorted(recorded, key=LeafSpec.key), organisms)
    _setup(store, inputs)
    _universes(store, inputs)
    _pairs(store, inputs)
    _searches(store, inputs, "leaves", leaves)
    _searches(store, inputs, "thresholds", threshold_samples(draws, organisms))
    _trees(store, inputs, draws, pilot_trees(draws, leaves, organisms))
    return store


def write_inputs(store: WireStore, inputs: PlanInputs) -> None:
    store.root.mkdir(parents=True, exist_ok=True)
    (store.root / _PLAN).write_text(inputs.model_dump_json(indent=2) + "\n")


def read_inputs(store: WireStore) -> PlanInputs:
    return PlanInputs.model_validate_json((store.root / _PLAN).read_text())


def plan_class(cassette: str) -> str:
    return cassette.split("/")[1]


def plan_cassettes(store: WireStore) -> list[Cassette]:
    ids = sorted(store.cassette_ids(), key=lambda c: (CLASSES.index(plan_class(c)), c))
    return [c for c in (store.read_cassette(i) for i in ids) if c is not None]


def _canonical(store: WireStore, cassettes: list[Cassette]) -> Iterator[JSONValue]:
    for cassette in cassettes:
        yield cassette.header.cassette
        for e in cassette.exchanges:
            response = store.read_body(e.response).decode() if e.response else None
            yield [e.host, e.method, e.path, [list(q) for q in e.query], e.body]
            yield [e.credential, e.status, response]


def dry_run(store: WireStore) -> PlanTotals:
    inputs = read_inputs(store)
    cassettes = plan_cassettes(store)
    classes = dict.fromkeys(CLASSES, 0)
    classes["setup"] = SESSION_REQUESTS
    sites = {inputs.host: SESSION_REQUESTS}
    for cassette in cassettes:
        classes[plan_class(cassette.header.cassette)] += len(cassette.exchanges)
        for exchange in cassette.exchanges:
            sites[exchange.host] = sites.get(exchange.host, 0) + 1
    content = [inputs.model_dump(mode="json"), *_canonical(store, cassettes)]
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return PlanTotals(
        classes=classes,
        sites=sites,
        total=sum(classes.values()),
        sha256=hashlib.sha256(canonical.encode()).hexdigest(),
    )
