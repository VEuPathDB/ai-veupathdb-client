from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Literal

from pydantic import BaseModel
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.facts import FactStore, Leaf, Missing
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
    SearchDefinition,
    SearchReportRequest,
    SentConfig,
    StepCreate,
    StepTreeWrite,
)
from veupathdb.testing.wire.models import Cassette, Exchange
from veupathdb.testing.wire.store import WireStore
from veupathdb.wdk import WDKIdentifier, WDKStepTree

_BOOLEAN = "boolean_question_"
_TRANSCRIPT_BOOLEAN = "boolean_question_TranscriptRecordClasses_TranscriptRecordClass"
_ORTHOLOGS = "GenesByOrthologs"
_ORTHOLOGS_TABLE = "Orthologs"
_GENE = "gene"
_SUCCESS = range(200, 300)
_STEP_REPORT = Shape(method="POST", template="/users/{u}/steps/{id}/reports/standard")
_DEFINITION = "/record-types/{rt}/searches/{s}"
_TREE_WRITES = (
    Shape(method="POST", template="/users/{u}/strategies"),
    Shape(method="PATCH", template="/users/{u}/strategies/{id}"),
    Shape(method="PUT", template="/users/{u}/strategies/{id}/step-tree"),
)

StepKind = Literal["leaf", "combine", "orthologs", "transform"]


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


class StepReport(BaseModel, frozen=True):
    seq: int
    kind: StepKind | None
    tree: Node | Missing
    answer: ReportAnswer | Missing


def _sha(exchange: Exchange) -> str:
    if exchange.response is None:
        message = f"{exchange.method} {exchange.path} has no recorded response"
        raise ValueError(message)
    return exchange.response


def _response(store: WireStore, exchange: Exchange) -> bytes:
    return store.read_body(_sha(exchange))


def _all_seen(cassette: Cassette, site_host: str) -> Iterator[_Seen]:
    for exchange in cassette.exchanges:
        if exchange.host != site_host:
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


def _seen(cassette: Cassette, site_host: str) -> Iterator[_Seen]:
    for one in _all_seen(cassette, site_host):
        if one.exchange.status in _SUCCESS:
            yield one


class SearchDefinitions(BaseModel, frozen=True):
    record_types: dict[str, str]
    taking_a_step: frozenset[str]


def _site_seen(store: WireStore, site_host: str) -> list[_Seen]:
    return [one for cassette in store.cassettes() for one in _seen(cassette, site_host)]


def search_definitions(store: WireStore, site_host: str) -> SearchDefinitions:
    seen = _site_seen(store, site_host)
    return SearchDefinitions(
        record_types=_record_types(seen),
        taking_a_step=frozenset(_taking_a_step(store, seen)),
    )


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


def _taking_a_step(store: WireStore, seen: list[_Seen]) -> set[str]:
    return {
        one.slots["{s}"]
        for one in seen
        if one.shape.template == _DEFINITION
        and SearchDefinition.model_validate_json(
            _response(store, one.exchange)
        ).takes_a_step()
    }


def _fed(node: WDKStepTree) -> Iterator[int]:
    if node.primary_input is not None:
        yield node.step_id
    for child in (node.primary_input, node.secondary_input):
        if child is not None:
            yield from _fed(child)


def _fed_steps(seen: list[_Seen]) -> set[int]:
    fed: set[int] = set()
    for one in seen:
        if one.shape not in _TREE_WRITES:
            continue
        tree = StepTreeWrite.model_validate_json(one.exchange.request_bytes()).step_tree
        if tree is not None:
            fed.update(_fed(tree))
    return fed


class _Steps:
    def __init__(
        self, store: WireStore, seen: list[_Seen], definitions: SearchDefinitions
    ) -> None:
        self._store = store
        self._specs: dict[int, _Step] = {}
        self._inputs: dict[int, tuple[int | None, int | None]] = {}
        self._unsettled: set[int] = set()
        self._record_types = definitions.record_types
        self._taking_a_step = definitions.taking_a_step
        self._fed = _fed_steps(seen)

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
            case shape if shape in _TREE_WRITES:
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
        if spec is None or self.kind(step) != "leaf":
            return None
        call = self._call_of(spec)
        return None if isinstance(call, Missing) else call

    def _call_of(self, spec: _Step) -> _Call | Missing:
        record_type = self._record_types.get(spec.search)
        if record_type is None:
            return Missing(what=f"record type of search {spec.search}")
        return _Call(
            record_type=record_type, search=spec.search, parameters=spec.parameters
        )

    def kind(self, step: int) -> StepKind | None:
        spec = self._specs.get(step)
        if spec is None:
            return None
        if spec.search == _TRANSCRIPT_BOOLEAN:
            return "combine"
        if spec.search == _ORTHOLOGS:
            return "orthologs"
        if (
            spec.search.startswith(_BOOLEAN)
            or spec.search in self._taking_a_step
            or step in self._fed
        ):
            return "transform"
        return "leaf"

    def tree(self, step: int) -> Node | Missing:
        spec = self._specs.get(step)
        if spec is None:
            return Missing(what=f"uncreated step {step}")
        if step in self._unsettled:
            return Missing(what=f"step {step} edited in the cassette")
        match self.kind(step):
            case "combine":
                return self._combine(step, spec)
            case "orthologs":
                return self._orthologs(step, spec)
            case "transform":
                return Missing(what=f"transform search {spec.search}")
            case _:
                return self._leaf(spec)

    def _leaf(self, spec: _Step) -> Node | Missing:
        call = self._call_of(spec)
        return call if isinstance(call, Missing) else LeafNode(key=call.key())

    def _combine(self, step: int, spec: _Step) -> Node | Missing:
        primary, secondary = self._inputs.get(step, (None, None))
        if primary is None or secondary is None:
            return Missing(what=f"inputs of step {step} are not set")
        left = self.tree(primary)
        if isinstance(left, Missing):
            return left
        right = self.tree(secondary)
        if isinstance(right, Missing):
            return right
        operator = BooleanParameters.model_validate(spec.parameters).bq_operator
        return CombineNode(op=operator, left=left, right=right)

    def _orthologs(self, step: int, spec: _Step) -> Node | Missing:
        primary, _ = self._inputs.get(step, (None, None))
        if primary is None:
            return Missing(what=f"inputs of step {step} are not set")
        source = self.tree(primary)
        if isinstance(source, Missing):
            return source
        values = OrthologParameters.model_validate(spec.parameters)
        return OrthologNode(
            input=source,
            organisms=frozenset(values.organism),
            syntenic=values.is_syntenic == "yes",
        )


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
    facts.put_leaf(call.key(), leaf)


def _stored(store: WireStore, facts: FactStore, steps: _Steps, seen: _Seen) -> bool:
    body = seen.exchange.request_bytes()
    match seen.shape:
        case shape if shape == _STEP_REPORT:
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
    definitions = search_definitions(store, site_host)
    with FactStore.open(out) as facts:
        for cassette in store.cassettes():
            seen = list(_seen(cassette, site_host))
            steps = _Steps(store, seen, definitions)
            for one in seen:
                steps.see(one)
                if _stored(store, facts, steps, one):
                    facts.put_keyed(one.exchange.key(), _sha(one.exchange))
                    facts.commit()


def _answer(store: WireStore, exchange: Exchange) -> ReportAnswer | Missing:
    if exchange.status not in _SUCCESS:
        return Missing(what=f"report answered status {exchange.status}")
    return ReportAnswer.model_validate_json(_response(store, exchange))


def recorded_reports(
    store: WireStore,
    cassette: Cassette,
    site_host: str,
    definitions: SearchDefinitions,
) -> list[StepReport]:
    seen = list(_seen(cassette, site_host))
    steps = _Steps(store, seen, definitions)
    for one in seen:
        steps.see(one)
    reports: list[StepReport] = []
    resolved: dict[int, tuple[StepKind | None, Node | Missing]] = {}
    for one in _all_seen(cassette, site_host):
        if one.shape != _STEP_REPORT:
            continue
        step = int(one.slots["{id}"])
        if step not in resolved:
            resolved[step] = (steps.kind(step), steps.tree(step))
        kind, tree = resolved[step]
        reports.append(
            StepReport(
                seq=one.exchange.seq,
                kind=kind,
                tree=tree,
                answer=_answer(store, one.exchange),
            )
        )
    return reports
