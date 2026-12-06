from __future__ import annotations

import hashlib
import json

from pydantic import BaseModel, ConfigDict

from veupathdb.json_types import JSONValue
from veupathdb.testing.wire.models import Cassette, Exchange
from veupathdb.testing.wire.store import WireStore

HOST = "qa.plasmodb.org"
SERVICE = "/plasmo.qa/service"
CLASSES: tuple[str, ...] = (
    "setup",
    "universe",
    "pairs",
    "leaves",
    "thresholds",
    "trees",
)
SETUP = "bench/setup/0-orthologs"
DEFINITIONS = "bench/setup/1-definitions"
ORTHOLOGS = "GenesByOrthologs"
PLAN_PREFIX = "strategist-bench-fill "
SESSION_REQUESTS = 5
CLOSING_REQUESTS = 2

_PLAN = "plan.json"
_CREATED = ("/steps", "/strategies")
_STRATEGIES = "/strategies"


class PlanInputs(BaseModel):
    model_config = ConfigDict(frozen=True)

    seed: int
    host: str = HOST
    service: str = SERVICE
    organisms: list[str]
    searches: dict[str, list[str]]

    def base_url(self) -> str:
        return f"https://{self.host}{self.service}"


class RunBound(BaseModel):
    model_config = ConfigDict(frozen=True)

    total: int
    sweeps: int
    closing: int

    def ceiling(self) -> int:
        return self.total + self.sweeps + self.closing


class PlanTotals(BaseModel):
    model_config = ConfigDict(frozen=True)

    classes: dict[str, int]
    sites: dict[str, int]
    total: int
    ceiling: int
    sha256: str

    def line(self) -> str:
        classes = " ".join(f"{name}={count}" for name, count in self.classes.items())
        sites = " ".join(f"{host}={count}" for host, count in self.sites.items())
        return (
            f"{classes}; {sites}; total={self.total}; ceiling={self.ceiling}; "
            f"sha256={self.sha256}"
        )


def plan_class(cassette: str) -> str:
    return cassette.split("/")[1]


def _creates(exchange: Exchange) -> bool:
    return exchange.method == "POST" and exchange.path.endswith(_CREATED)


def _canonical(exchange: Exchange, bodies: dict[str, bytes]) -> JSONValue:
    response = bodies[exchange.response].decode() if exchange.response else None
    return [
        exchange.seq,
        exchange.host,
        exchange.method,
        exchange.path,
        [list(pair) for pair in exchange.query],
        exchange.body,
        exchange.body_base64,
        exchange.epoch,
        exchange.credential,
        exchange.status,
        response,
    ]


class Plan(BaseModel):
    model_config = ConfigDict(frozen=True)

    inputs: PlanInputs
    cassettes: list[Cassette]
    bodies: dict[str, bytes]

    def read_body(self, sha: str) -> bytes:
        return self.bodies[sha]

    def sweep_reserve(self) -> int:
        creates = [
            sum(_creates(exchange) for exchange in cassette.exchanges)
            for cassette in self.cassettes
        ]
        return max(creates, default=0) + CLOSING_REQUESTS

    def run_bound(self) -> RunBound:
        strategies = sum(
            exchange.method == "POST" and exchange.path.endswith(_STRATEGIES)
            for cassette in self.cassettes
            for exchange in cassette.exchanges
        )
        return RunBound(
            total=self._total(), sweeps=self.sweep_reserve(), closing=1 + strategies
        )

    def _classes(self) -> dict[str, int]:
        classes = dict.fromkeys(CLASSES, 0)
        classes["setup"] = SESSION_REQUESTS
        for cassette in self.cassettes:
            classes[plan_class(cassette.header.cassette)] += len(cassette.exchanges)
        return classes

    def _total(self) -> int:
        return sum(self._classes().values())

    def totals(self) -> PlanTotals:
        classes = self._classes()
        sites = {self.inputs.host: SESSION_REQUESTS}
        for cassette in self.cassettes:
            for exchange in cassette.exchanges:
                sites[exchange.host] = sites.get(exchange.host, 0) + 1
        content: list[JSONValue] = [self.inputs.model_dump(mode="json")]
        for cassette in self.cassettes:
            content.append(cassette.header.cassette)
            content.extend(_canonical(e, self.bodies) for e in cassette.exchanges)
        canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
        return PlanTotals(
            classes=classes,
            sites=sites,
            total=sum(classes.values()),
            ceiling=self.run_bound().ceiling(),
            sha256=hashlib.sha256(canonical.encode()).hexdigest(),
        )


def write_inputs(store: WireStore, inputs: PlanInputs) -> None:
    store.root.mkdir(parents=True, exist_ok=True)
    (store.root / _PLAN).write_text(inputs.model_dump_json(indent=2) + "\n")


def load_plan(store: WireStore) -> Plan:
    inputs = PlanInputs.model_validate_json((store.root / _PLAN).read_text())
    ids = sorted(store.cassette_ids(), key=lambda c: (CLASSES.index(plan_class(c)), c))
    cassettes = [c for c in (store.read_cassette(i) for i in ids) if c is not None]
    bodies = {
        exchange.response: store.read_body(exchange.response)
        for cassette in cassettes
        for exchange in cassette.exchanges
        if exchange.response
    }
    return Plan(inputs=inputs, cassettes=cassettes, bodies=bodies)


def dry_run(store: WireStore) -> PlanTotals:
    return load_plan(store).totals()
