from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from pydantic import BaseModel
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.facts import FactStore, Leaf
from veupathdb.testing.wire.bench.inventory import Shape, shape_of
from veupathdb.testing.wire.bench.leaf_key import leaf_key
from veupathdb.testing.wire.bench.tree import (
    CombineNode,
    LeafNode,
    Node,
    OrthologNode,
)
from veupathdb.testing.wire.bench.wdk_bodies import (
    BooleanParameters,
    OrthologParameters,
    RecordAnswer,
    RecordRequest,
    ReportAnswer,
    ReportRequest,
    SearchReportRequest,
    SentConfig,
    StepCreate,
    StepTreeWrite,
)
from veupathdb.testing.wire.models import Cassette, Exchange
from veupathdb.testing.wire.store import WireStore
from veupathdb.wdk import WDKIdentifier, WDKStepTree

_BOOLEAN = "boolean_question_"
_ORTHOLOGS = "GenesByOrthologs"
_ORTHOLOGS_TABLE = "Orthologs"
_GENE = "gene"
_SUCCESS = range(200, 300)


class _Call(BaseModel, frozen=True):
    record_type: str
    search: str
    parameters: dict[str, str]

    def key(self) -> str:
        return leaf_key(self.record_type, self.search, self.parameters)


class _Step(BaseModel, frozen=True):
    search: str
    parameters: dict[str, str]


class _Seen(BaseModel, frozen=True):
    exchange: Exchange
    shape: Shape
    slots: dict[str, str]


def _sha(exchange: Exchange) -> str:
    if exchange.response is None:
        message = f"{exchange.method} {exchange.path} has no recorded response"
        raise ValueError(message)
    return exchange.response


def _response(store: WireStore, exchange: Exchange) -> bytes:
    return store.read_body(_sha(exchange))


def _seen(cassette: Cassette, site_host: str) -> Iterator[_Seen]:
    for exchange in cassette.exchanges:
        if exchange.host != site_host or exchange.status not in _SUCCESS:
            continue
        shape = shape_of(exchange.method, exchange.path)
        names = shape.template.strip("/").split("/")
        values = exchange.path.strip("/").split("/")[-len(names) :]
        slots = {
            name: value
            for name, value in zip(names, values, strict=True)
            if name.startswith("{")
        }
        yield _Seen(exchange=exchange, shape=shape, slots=slots)


def _record_types(seen: list[_Seen]) -> dict[str, str]:
    record_types: dict[str, str] = {}
    for one in seen:
        if "{rt}" not in one.slots or "{s}" not in one.slots:
            continue
        search, record_type = one.slots["{s}"], one.slots["{rt}"]
        held = record_types.setdefault(search, record_type)
        if held != record_type:
            message = f"search {search} is under record types {held} and {record_type}"
            raise ValueError(message)
    return record_types


def _input(node: WDKStepTree | None) -> int | None:
    return None if node is None else node.step_id


class _Steps:
    def __init__(self, store: WireStore, seen: list[_Seen]) -> None:
        self._store = store
        self._specs: dict[int, _Step] = {}
        self._inputs: dict[int, tuple[int | None, int | None]] = {}
        self._unsettled: set[int] = set()
        self._record_types = _record_types(seen)

    def see(self, seen: _Seen) -> None:
        body = seen.exchange.request_bytes()
        match seen.shape:
            case Shape(method="POST", template="/users/{u}/steps"):
                created = WDKIdentifier.model_validate_json(
                    _response(self._store, seen.exchange)
                )
                spec = StepCreate.model_validate_json(body)
                self._specs[created.id] = _Step(
                    search=spec.search_name, parameters=spec.search_config.parameters
                )
            case Shape(method="PUT", template="/users/{u}/steps/{id}/search-config"):
                self._edit(int(seen.slots["{id}"]), body)
            case (
                Shape(method="POST", template="/users/{u}/strategies")
                | Shape(method="PATCH", template="/users/{u}/strategies/{id}")
                | Shape(method="PUT", template="/users/{u}/strategies/{id}/step-tree")
            ):
                tree = StepTreeWrite.model_validate_json(body).step_tree
                if tree is not None:
                    self._settle(tree)
            case _:
                pass

    def _edit(self, step: int, body: bytes) -> None:
        spec = self._specs.get(step)
        if spec is None:
            return
        config = SentConfig.model_validate_json(body)
        self._specs[step] = _Step(search=spec.search, parameters=config.parameters)
        self._unsettled.add(step)

    def _settle(self, node: WDKStepTree) -> None:
        inputs = (_input(node.primary_input), _input(node.secondary_input))
        if self._inputs.setdefault(node.step_id, inputs) != inputs:
            self._unsettled.add(node.step_id)
        for child in (node.primary_input, node.secondary_input):
            if child is not None:
                self._settle(child)

    def call(self, step: int) -> _Call | None:
        spec = self._specs.get(step)
        if (
            spec is None
            or spec.search.startswith(_BOOLEAN)
            or spec.search == _ORTHOLOGS
        ):
            return None
        record_type = self._record_types.get(spec.search)
        if record_type is None:
            return None
        return _Call(
            record_type=record_type, search=spec.search, parameters=spec.parameters
        )

    def steps(self) -> list[int]:
        return list(self._specs)

    def tree(self, step: int) -> Node | None:
        spec = self._specs.get(step)
        if spec is None or step in self._unsettled:
            return None
        if spec.search.startswith(_BOOLEAN):
            return self._combine(step, spec)
        if spec.search == _ORTHOLOGS:
            return self._orthologs(step, spec)
        call = self.call(step)
        return None if call is None else LeafNode(key=call.key())

    def _subtree(self, step: int | None) -> Node | None:
        return None if step is None else self.tree(step)

    def _combine(self, step: int, spec: _Step) -> Node | None:
        primary, secondary = self._inputs.get(step, (None, None))
        left = self._subtree(primary)
        right = self._subtree(secondary)
        if left is None or right is None:
            return None
        operator = BooleanParameters.model_validate(spec.parameters).bq_operator
        return CombineNode(op=operator, left=left, right=right)

    def _orthologs(self, step: int, spec: _Step) -> Node | None:
        primary, _ = self._inputs.get(step, (None, None))
        source = self._subtree(primary)
        if source is None:
            return None
        values = OrthologParameters.model_validate(spec.parameters)
        return OrthologNode(
            input=source,
            organisms=frozenset(values.organism),
            syntenic=values.is_syntenic == "yes",
        )


def _detail(leaf: Leaf) -> tuple[bool, bool]:
    return leaf.bits is not None, leaf.order is not None


def _put_leaf(facts: FactStore, key: str, leaf: Leaf) -> None:
    held = facts.leaf(key)
    if held is not None:
        if held.counts != leaf.counts:
            message = f"leaf {key} has counts {held.counts} and {leaf.counts}"
            raise ValueError(message)
        if held.bits is not None and leaf.bits is not None and held.bits != leaf.bits:
            message = f"leaf {key} has two whole reads with other records"
            raise ValueError(message)
        if _detail(held) > _detail(leaf):
            return
    facts.put_leaf(key, leaf)


def _read(
    facts: FactStore,
    call: _Call | None,
    request: ReportRequest,
    answer: ReportAnswer,
    exchange: Exchange,
) -> None:
    order = [facts.index.add(record.id) for record in answer.records]
    if call is None:
        return
    whole = answer.meta.whole()
    leaf = Leaf(
        search=call.search,
        parameters=call.parameters,
        status=exchange.status,
        counts=answer.meta.counts(),
        bits=FrozenBitMap(order) if whole else None,
        order=order if whole and not request.report_config.sorting else None,
        ms=exchange.ms,
    )
    _put_leaf(facts, call.key(), leaf)


def _stored(store: WireStore, facts: FactStore, steps: _Steps, seen: _Seen) -> bool:
    body = seen.exchange.request_bytes()
    match seen.shape:
        case Shape(method="POST", template="/users/{u}/steps/{id}/reports/standard"):
            answer = ReportAnswer.model_validate_json(_response(store, seen.exchange))
            request = ReportRequest.model_validate_json(body)
            call = steps.call(int(seen.slots["{id}"]))
            _read(facts, call, request, answer, seen.exchange)
        case Shape(
            method="POST", template="/record-types/{rt}/searches/{s}/reports/standard"
        ):
            answer = ReportAnswer.model_validate_json(_response(store, seen.exchange))
            searched = SearchReportRequest.model_validate_json(body)
            call = _Call(
                record_type=seen.slots["{rt}"],
                search=seen.slots["{s}"],
                parameters=searched.search_config.parameters,
            )
            _read(facts, call, searched, answer, seen.exchange)
        case Shape(method="POST", template="/record-types/{rt}/records"):
            if _ORTHOLOGS_TABLE not in RecordRequest.model_validate_json(body).tables:
                return False
            if seen.slots["{rt}"] != _GENE:
                message = f"an Orthologs read of record type {seen.slots['{rt}']}"
                raise ValueError(message)
            record = RecordAnswer.model_validate_json(_response(store, seen.exchange))
            facts.put_relations(record.gene, record.relations())
        case _:
            return False
    return True


def facts_from_wire(store: WireStore, site_host: str, out: Path) -> None:
    with FactStore.open(out) as facts:
        for cassette in store.cassettes():
            seen = list(_seen(cassette, site_host))
            steps = _Steps(store, seen)
            for one in seen:
                steps.see(one)
                if _stored(store, facts, steps, one):
                    facts.put_keyed(one.exchange.key(), _sha(one.exchange))
                    facts.commit()


def recorded_trees(
    store: WireStore, cassette: Cassette, site_host: str
) -> dict[str, Node]:
    seen = list(_seen(cassette, site_host))
    steps = _Steps(store, seen)
    for one in seen:
        steps.see(one)
    trees: dict[str, Node] = {}
    for step in steps.steps():
        tree = steps.tree(step)
        if tree is not None:
            trees[str(step)] = tree
    return trees
