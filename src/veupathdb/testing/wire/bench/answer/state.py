from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic.alias_generators import to_camel

from veupathdb.json_types import JSONValue
from veupathdb.testing.wire.bench.answer.account import (
    PERMISSIONS,
    STUDIES,
    account_search,
    without_user_studies,
)
from veupathdb.testing.wire.bench.answer.admission import admitted
from veupathdb.testing.wire.bench.answer.judged import state_same
from veupathdb.testing.wire.bench.answer.model import (
    Answered,
    AnswerRequest,
    CaseState,
    CombineStep,
    LeafStep,
    Miss,
    OrthologStep,
    StepForm,
    StepRecord,
    StrategyRecord,
)
from veupathdb.testing.wire.bench.answer.recorded import (
    Disagreeing,
    Template,
    compact,
    record_type_of,
    recorded,
)
from veupathdb.testing.wire.bench.answer.state_json import (
    STEP_READ,
    STRATEGY_LIST,
    STRATEGY_READ,
    Read,
    list_json,
    members,
    step_json,
    strategy_json,
)
from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.bench.tree import LeafNode
from veupathdb.testing.wire.bench.wdk_bodies import (
    GENE_RESULT,
    LEFT_INPUT,
    RIGHT_INPUT,
    BooleanParameters,
    OrthologParameters,
    SentConfig,
    search_kind,
)
from veupathdb.testing.wire.models import Exchange
from veupathdb.wdk import WDKStepTree

_STEPS = "/users/{u}/steps"
_SEARCH_CONFIG = "/users/{u}/steps/{id}/search-config"
_STEP_TREE = "/users/{u}/strategies/{id}/step-tree"
_DUPLICATED = "/users/{u}/strategies/{id}/duplicated-step-tree"
_DATASETS = "/users/{u}/datasets"


class _Sent(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra="forbid", frozen=True)


class _StepCreate(_Sent):
    search_name: str
    search_config: SentConfig
    custom_name: str | None = None


class _StrategyCreate(_Sent):
    name: str
    description: str = ""
    is_saved: Literal[False] = False
    is_public: Literal[False] = False
    step_tree: WDKStepTree


class _TreeWrite(_Sent):
    step_tree: WDKStepTree


class _StrategyPatch(_Sent):
    name: str | None = None
    description: str | None = None
    is_saved: bool | None = None


class _Duplicate(_Sent):
    pass


class _IdList(_Sent):
    ids: list[str]


class _DatasetCreate(_Sent):
    source_type: Literal["idList"]
    source_content: _IdList


@dataclass(frozen=True)
class _Call:
    request: AnswerRequest
    case: CaseState
    snapshot: Snapshot
    slots: dict[str, str]

    def id(self) -> int:
        return int(self.slots["{id}"])

    def answered(
        self, status: int, template: str, body: bytes, latency_ms: float = 0.0
    ) -> Answered | Miss:
        method = self.request.method
        held = recorded(self.snapshot).template(method, template, status)
        if held is None:
            return Miss(reason=f"no recorded {status} of {method} {template}")
        return Answered(
            status=status,
            body=body,
            content_type=held.exchange.content_type,
            latency_ms=latency_ms,
        )

    def read(self, template: str, read: Read | Miss) -> Answered | Miss:
        if isinstance(read, Miss):
            return read
        return self.answered(200, template, compact(read.body), read.latency_ms)

    def created(self, template: str, minted: int) -> Answered | Miss:
        held = recorded(self.snapshot).template("POST", template, 200)
        if held is None:
            return Miss(reason=f"no recorded 200 of POST {template}")
        body = held.json_object()
        body["id"] = minted
        return self.answered(200, template, compact(body))

    def absent(self, template: str, given: int) -> Answered | Miss:
        method = self.request.method
        held = recorded(self.snapshot).template(method, template, 404)
        if held is None:
            return Miss(reason=f"no recorded 404 of {method} {template}")
        body = held.body.replace(held.recorded_id().encode(), str(given).encode())
        return self.answered(404, template, body)


def _parsed[T: BaseModel](kind: type[T], call: _Call) -> T | Miss:
    try:
        return kind.model_validate_json(call.request.body or b"{}")
    except ValidationError as error:
        first = error.errors()[0]
        return Miss(reason=f"a body the state family cannot judge: {first['msg']}")


def _record_type(search: str, snapshot: Snapshot) -> str | Miss:
    held = record_type_of(search, snapshot.record_types)
    if held is None:
        return Miss(reason=f"record type of search {search}")
    return held


def _combine(parameters: dict[str, str]) -> StepForm | Miss:
    if any(v for k, v in parameters.items() if k.startswith((LEFT_INPUT, RIGHT_INPUT))):
        return Miss(reason="a new combine names its inputs")
    return CombineStep(op=BooleanParameters.model_validate(parameters).bq_operator)


def _orthologs(parameters: dict[str, str]) -> StepForm | Miss:
    if parameters.get(GENE_RESULT, ""):
        return Miss(reason="a new transform names its input")
    values = OrthologParameters.model_validate(parameters)
    return OrthologStep(
        organisms=frozenset(values.organism), syntenic=values.is_syntenic == "yes"
    )


def _leaf(
    search: str, record_type: str, parameters: dict[str, str], call: _Call
) -> StepForm | Miss:
    match call.case.search_node(record_type, search, parameters):
        case Miss() as missed:
            return missed
        case LeafNode(key=key) if call.snapshot.facts.leaf(key) is None:
            return Miss(reason=f"leaf {search} {key} is not in the snapshot")
        case node:
            return LeafStep(node=node)


def _judged(
    search: str, record_type: str, parameters: dict[str, str], call: _Call
) -> StepForm | Miss:
    match search_kind(search, call.snapshot.taking_a_step):
        case "combine":
            return _combine(parameters)
        case "orthologs":
            return _orthologs(parameters)
        case "transform":
            return Miss(reason=f"transform search {search}")
        case _:
            return _leaf(search, record_type, parameters, call)


def _form(
    search: str, record_type: str, parameters: dict[str, str], call: _Call
) -> StepForm | Miss:
    try:
        return _judged(search, record_type, parameters, call)
    except ValidationError as error:
        return Miss(reason=f"parameters of {search}: {error.errors()[0]['msg']}")


def _replayed_refusal(
    record_type: str, search: str, parameters: dict[str, str], call: _Call
) -> Answered | Miss | None:
    match recorded(call.snapshot).refusal(record_type, search, parameters):
        case Disagreeing():
            return Miss(
                reason=f"the recorded refusals of {record_type} {search} disagree"
            )
        case Template() as refused:
            return Answered(
                status=refused.exchange.status,
                body=refused.body,
                content_type=refused.exchange.content_type,
            )
        case _:
            return None


def _create_step(call: _Call) -> Answered | Miss:
    sent = _parsed(_StepCreate, call)
    if isinstance(sent, Miss):
        return sent
    scoped = account_search(sent.search_name)
    if scoped is not None:
        return Miss(reason=scoped)
    parameters = sent.search_config.parameters
    record_type = _record_type(sent.search_name, call.snapshot)
    if isinstance(record_type, Miss):
        return record_type
    refused = _replayed_refusal(record_type, sent.search_name, parameters, call)
    if refused is not None:
        return refused
    form = _form(sent.search_name, record_type, parameters, call)
    if isinstance(form, Miss):
        return form
    minted = call.case.step_ids.next()
    call.case.steps[minted] = StepRecord(
        id=minted,
        search=sent.search_name,
        record_type=record_type,
        parameters=parameters,
        custom_name=sent.custom_name,
        form=form,
        created=call.case.writes.next(),
    )
    return call.created(_STEPS, minted)


def _step(call: _Call) -> StepRecord | Miss:
    given = call.id()
    step = call.case.steps.get(given)
    if step is None or step.deleted:
        return Miss(reason=f"step {given} is not in the case")
    return step


def _read_step(call: _Call) -> Answered | Miss:
    step = _step(call)
    if isinstance(step, Miss):
        return step
    return call.read(STEP_READ, step_json(step, call.case, call.snapshot, "RUNNABLE"))


def _edit_step(call: _Call) -> Answered | Miss:
    step = _step(call)
    if isinstance(step, Miss):
        return step
    sent = _parsed(SentConfig, call)
    if isinstance(sent, Miss):
        return sent
    if step.form.kind != "leaf":
        return Miss(reason=f"a search-config edit of a {step.form.kind} step")
    form = _form(step.search, step.record_type, sent.parameters, call)
    if isinstance(form, Miss):
        return form
    call.case.steps[step.id] = step.model_copy(
        update={"parameters": sent.parameters, "form": form}
    )
    if step.strategy is not None:
        held = call.case.strategies[step.strategy]
        call.case.strategies[held.id] = held.model_copy(
            update={"modified": call.case.writes.next()}
        )
    return call.answered(204, _SEARCH_CONFIG, b"")


def _delete_step(call: _Call) -> Answered | Miss:
    step = _step(call)
    if isinstance(step, Miss):
        return step
    if step.strategy is not None:
        return Miss(reason=f"a delete of step {step.id} inside a strategy")
    call.case.steps[step.id] = step.model_copy(update={"deleted": True})
    return call.answered(204, STEP_READ, b"")


def _input(node: WDKStepTree | None) -> int | None:
    return None if node is None else node.step_id


def _placed(
    node: WDKStepTree, step: StepRecord, strategy: int, case: CaseState
) -> Miss | None:
    if step.strategy not in (None, strategy):
        return Miss(reason=f"step {step.id} belongs to strategy {step.strategy}")
    inputs = [i for i in (node.primary_input, node.secondary_input) if i is not None]
    if len(inputs) != step.form.arity() or (inputs and node.primary_input is None):
        return Miss(reason=f"step {step.id} takes {step.form.arity()} inputs")
    for child in inputs:
        held = case.steps.get(child.step_id)
        if held is not None and held.record_type != step.record_type:
            return Miss(reason=f"step {step.id} joins two record types")
    return None


def _place(
    tree: WDKStepTree, strategy: int, case: CaseState
) -> dict[int, StepRecord] | Miss:
    placed: dict[int, StepRecord] = {}
    pending = [tree]
    while pending:
        node = pending.pop()
        step = case.steps.get(node.step_id)
        if step is None or step.deleted:
            return Miss(reason=f"step {node.step_id} is not in the case")
        if step.id in placed:
            return Miss(reason=f"step {step.id} is twice in one tree")
        refused = _placed(node, step, strategy, case)
        if refused is not None:
            return refused
        placed[step.id] = step.model_copy(
            update={
                "strategy": strategy,
                "primary": _input(node.primary_input),
                "secondary": _input(node.secondary_input),
            }
        )
        pending.extend(i for i in (node.secondary_input, node.primary_input) if i)
    return placed


def _create_strategy(call: _Call) -> Answered | Miss:
    sent = _parsed(_StrategyCreate, call)
    if isinstance(sent, Miss):
        return sent
    minted = call.case.strategy_ids.next()
    placed = _place(sent.step_tree, minted, call.case)
    if isinstance(placed, Miss):
        return placed
    call.case.steps.update(placed)
    call.case.strategies[minted] = StrategyRecord(
        id=minted,
        name=sent.name,
        description=sent.description,
        is_saved=sent.is_saved,
        is_public=sent.is_public,
        root=sent.step_tree.step_id,
        created=(made := call.case.writes.next()),
        modified=made,
    )
    return call.created(STRATEGY_LIST, minted)


def _strategy(call: _Call) -> StrategyRecord | Answered | Miss:
    given = call.id()
    strategy = call.case.strategies.get(given)
    if strategy is None:
        return call.absent(STRATEGY_READ, given)
    if strategy.deleted:
        return Miss(reason=f"strategy {given} is deleted")
    return strategy


def _read_strategy(call: _Call) -> Answered | Miss:
    strategy = _strategy(call)
    if not isinstance(strategy, StrategyRecord):
        return strategy
    return call.read(STRATEGY_READ, strategy_json(strategy, call.case, call.snapshot))


def _list_strategies(call: _Call) -> Answered | Miss:
    return call.read(STRATEGY_LIST, list_json(call.case, call.snapshot))


def _patch_strategy(call: _Call) -> Answered | Miss:
    strategy = _strategy(call)
    if not isinstance(strategy, StrategyRecord):
        return strategy
    sent = _parsed(_StrategyPatch, call)
    if isinstance(sent, Miss):
        return sent
    changed = sent.model_dump(exclude_none=True)
    if changed:
        call.case.strategies[strategy.id] = strategy.model_copy(
            update={**changed, "modified": call.case.writes.next()}
        )
    return call.answered(204, STRATEGY_READ, b"")


def _delete_strategy(call: _Call) -> Answered | Miss:
    strategy = _strategy(call)
    if not isinstance(strategy, StrategyRecord):
        return strategy
    call.case.strategies[strategy.id] = strategy.model_copy(update={"deleted": True})
    return call.answered(204, STRATEGY_READ, b"")


def _put_tree(call: _Call) -> Answered | Miss:
    strategy = _strategy(call)
    if not isinstance(strategy, StrategyRecord):
        return strategy
    sent = _parsed(_TreeWrite, call)
    if isinstance(sent, Miss):
        return sent
    placed = _place(sent.step_tree, strategy.id, call.case)
    if isinstance(placed, Miss):
        return placed
    for step in members(strategy.root, call.case):
        if step.id not in placed:
            call.case.steps[step.id] = step.model_copy(
                update={"strategy": None, "primary": None, "secondary": None}
            )
    call.case.steps.update(placed)
    call.case.strategies[strategy.id] = strategy.model_copy(
        update={"root": sent.step_tree.step_id, "modified": call.case.writes.next()}
    )
    return call.answered(204, _STEP_TREE, b"")


def _copied(root: int, case: CaseState) -> dict[str, JSONValue]:
    step = case.steps[root]
    minted = case.step_ids.next()
    case.steps[minted] = step.model_copy(
        update={
            "id": minted,
            "strategy": None,
            "primary": None,
            "secondary": None,
            "sized": False,
            "created": case.writes.next(),
        }
    )
    tree: dict[str, JSONValue] = {"stepId": minted}
    if step.primary is not None:
        tree["primaryInput"] = _copied(step.primary, case)
    if step.secondary is not None:
        tree["secondaryInput"] = _copied(step.secondary, case)
    return tree


def _duplicate(call: _Call) -> Answered | Miss:
    strategy = _strategy(call)
    if not isinstance(strategy, StrategyRecord):
        return strategy
    sent = _parsed(_Duplicate, call)
    if isinstance(sent, Miss):
        return sent
    held = recorded(call.snapshot).template("POST", _DUPLICATED, 200)
    if held is None:
        return Miss(reason=f"no recorded 200 of POST {_DUPLICATED}")
    body = held.json_object()
    body["stepTree"] = _copied(strategy.root, call.case)
    return call.answered(200, _DUPLICATED, compact(body))


def _eda_listing(call: _Call) -> Answered | Miss:
    template = call.request.shape().template
    held = recorded(call.snapshot).template("GET", template, 200)
    if held is None:
        return Miss(reason=f"no recorded 200 of GET {template}")
    return call.answered(200, template, without_user_studies(template, held.body))


def _create_dataset(call: _Call) -> Answered | Miss:
    sent = _parsed(_DatasetCreate, call)
    if isinstance(sent, Miss):
        return sent
    ids = sent.source_content.ids
    if not ids:
        return Miss(reason="an empty id list")
    return call.created(_DATASETS, call.case.dataset(ids))


_HANDLERS: Mapping[tuple[str, str], Callable[[_Call], Answered | Miss]] = (
    MappingProxyType(
        {
            ("POST", _STEPS): _create_step,
            ("GET", STEP_READ): _read_step,
            ("PUT", _SEARCH_CONFIG): _edit_step,
            ("DELETE", STEP_READ): _delete_step,
            ("POST", STRATEGY_LIST): _create_strategy,
            ("GET", STRATEGY_LIST): _list_strategies,
            ("GET", STRATEGY_READ): _read_strategy,
            ("PATCH", STRATEGY_READ): _patch_strategy,
            ("DELETE", STRATEGY_READ): _delete_strategy,
            ("PUT", _STEP_TREE): _put_tree,
            ("POST", _DUPLICATED): _duplicate,
            ("POST", _DATASETS): _create_dataset,
            ("GET", PERMISSIONS): _eda_listing,
            ("GET", STUDIES): _eda_listing,
        }
    )
)


SERVED = frozenset(f"{method} {template}" for method, template in _HANDLERS)


def answer(
    request: AnswerRequest, case: CaseState, snapshot: Snapshot
) -> Answered | Miss:
    shape = request.shape()
    handler = _HANDLERS.get((shape.method, shape.template))
    if handler is None:
        return Miss(reason=f"{shape.method} {shape.template} is not served by state")
    slots = request.slots()
    return handler(_Call(request=request, case=case, snapshot=snapshot, slots=slots))


def apply_seed(exchange: Exchange, case: CaseState, snapshot: Snapshot) -> Miss | None:
    if not snapshot.state.holds(exchange):
        return Miss(reason="the seed is not in the snapshot's recordings")
    before = snapshot.state.body(exchange) or b""
    request = AnswerRequest(
        host=exchange.host,
        method=exchange.method,
        path=case.seeded.rewrite_path(exchange.path),
        query=tuple(exchange.query),
        body=case.seeded.rewrite_body(exchange.request_bytes().decode()).encode(),
    )
    refused = admitted(request, "state")
    if refused is not None:
        return refused
    answered = answer(request, case, snapshot)
    if isinstance(answered, Miss):
        return answered
    if answered.status != exchange.status:
        return Miss(
            reason=f"the seed answered {answered.status}, recorded {exchange.status}"
        )
    case.seeded.learn(exchange, before, answered.body)
    shape = shape_of(exchange.method, exchange.path)
    kind = f"{shape.method} {shape.template}"
    if not state_same(kind, answered.body, before, case.seeded):
        return Miss(reason=f"the seed answered another body than {kind} recorded")
    return None
