from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from veupathdb.json_types import JSONObject, JSONValue
from veupathdb.testing.wire.bench.answer import computed
from veupathdb.testing.wire.bench.answer.model import (
    CaseState,
    CombineStep,
    Miss,
    OrthologStep,
    StepRecord,
    StrategyRecord,
)
from veupathdb.testing.wire.bench.answer.recorded import recorded
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.bench.wdk_bodies import (
    DEFAULT_FILTER,
    GENE_RESULT,
    LEFT_INPUT,
    RIGHT_INPUT,
    TRANSCRIPT,
    SearchData,
    is_step_input,
)
from veupathdb.testing.wire.key import FAKE_USER_ID
from veupathdb.wdk import WDKFilterValue

STEP_READ = "/users/{u}/steps/{id}"
STRATEGY_READ = "/users/{u}/strategies/{id}"
STRATEGY_LIST = "/users/{u}/strategies"
_ESTIMATED_SIZE = "estimatedSize"
_DESCRIPTION = "description"
_GENE_BOOLEAN = "gene_boolean_filter_array"
_GENE_BOOLEAN_VALUES = MappingProxyType(
    {"INTERSECT": ["YY"], "UNION": ["YY", "YN", "NY"], "MINUS": ["YN"]}
)


_ECHOED = frozenset({"string", "single-pick-vocabulary", "input-dataset"})
_JSON: TypeAdapter[JSONValue] = TypeAdapter(JSONValue)


_CREATED = "createdTime"
_LAST_RUN = "lastRunTime"
_LAST_MODIFIED = "lastModified"
_LAST_VIEWED = "lastViewed"
_RELEASE = "releaseVersion"
_EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
_FRACTION = re.compile(r"\.(\d+)$")
_MILLISECONDS = 3


class _Stamps(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    created: str | None = Field(default=None, alias=_CREATED)
    last_run: str | None = Field(default=None, alias=_LAST_RUN)
    last_modified: str | None = Field(default=None, alias=_LAST_MODIFIED)
    last_viewed: str | None = Field(default=None, alias=_LAST_VIEWED)


def _stamped(recorded: str | None, tick: int) -> str:
    found = None if recorded is None else _FRACTION.search(recorded)
    digits = _MILLISECONDS if found is None else len(found.group(1))
    at = _EPOCH + timedelta(seconds=tick)
    return f"{at:%Y-%m-%dT%H:%M:%S}.{at.microsecond:06d}"[: 20 + digits]


class Read(BaseModel):
    model_config = ConfigDict(frozen=True)

    body: JSONValue
    latency_ms: float = 0.0


def _filter(name: str, values: list[str]) -> JSONValue:
    held: list[JSONValue] = list(values)
    return _dumped(WDKFilterValue(name=name, value={"values": held}))


def _dumped(sent: WDKFilterValue) -> JSONValue:
    return _JSON.validate_python(sent.model_dump(mode="json"))


def default_filters(step: StepRecord) -> list[JSONValue] | Miss:
    if step.record_type != TRANSCRIPT:
        return Miss(reason=f"default filters of record type {step.record_type}")
    match step.form:
        case CombineStep(op=op):
            values = _GENE_BOOLEAN_VALUES.get(op)
            if values is None:
                return Miss(reason=f"default filter of a {op} combine")
            return [_filter(_GENE_BOOLEAN, values)]
        case _:
            return [_dumped(DEFAULT_FILTER)]


def _input(step_id: int | None) -> str:
    return "" if step_id is None else str(step_id)


def _json_valued(value: str) -> bool:
    try:
        parsed = _JSON.validate_json(value)
    except ValidationError:
        return False
    match parsed:
        case dict() | list():
            return True
        case _:
            return False


def _echoed(kind: str | None, sent: str) -> bool:
    return kind in _ECHOED and not _json_valued(sent)


def _returned(step: StepRecord, snapshot: Snapshot) -> dict[str, str] | Miss:
    held = recorded(snapshot).definitions.get(step.search)
    returned: dict[str, str] = {}
    for name, sent in step.parameters.items():
        read = snapshot.facts.parameter_value(step.search, name, sent)
        kind = None if held is None else held.parameter_type(name)
        if read is None and not (is_step_input(name) or _echoed(kind, sent)):
            return Miss(
                reason=f"the read-back form of {step.search} {name} {sent}"
                " is not learned"
            )
        returned[name] = sent if read is None else read
    return returned


def read_parameters(step: StepRecord, snapshot: Snapshot) -> dict[str, str] | Miss:
    inputs: dict[str, str] = {}
    match step.form:
        case CombineStep():
            for name in step.parameters:
                if name.startswith(LEFT_INPUT):
                    inputs[name] = _input(step.primary)
                if name.startswith(RIGHT_INPUT):
                    inputs[name] = _input(step.secondary)
        case OrthologStep():
            inputs[GENE_RESULT] = _input(step.primary)
        case _:
            pass
    returned = _returned(step, snapshot)
    if isinstance(returned, Miss):
        return returned
    return {**returned, **inputs}


def definition(step: StepRecord, snapshot: Snapshot) -> SearchData | Miss:
    held = recorded(snapshot).definitions.get(step.search)
    if held is None or held.display_name is None or held.short_display_name is None:
        return Miss(reason=f"definition of search {step.search}")
    return held


def _sized(
    body: JSONObject, step: StepRecord, case: CaseState, snapshot: Snapshot
) -> Read | Miss:
    body.pop(_ESTIMATED_SIZE, None)
    if not step.sized:
        return Read(body=body)
    sized = computed.estimated_size(step.id, case, snapshot)
    if isinstance(sized, Miss):
        return sized
    if sized.size >= 0:
        body[_ESTIMATED_SIZE] = sized.size
    return Read(body=body, latency_ms=sized.latency_ms)


def step_json(
    step: StepRecord,
    case: CaseState,
    snapshot: Snapshot,
    level: Literal["RUNNABLE", "SEMANTIC"],
) -> Read | Miss:
    template = recorded(snapshot).template("GET", STEP_READ, 200)
    if template is None:
        return Miss(reason="no recorded step read")
    held = definition(step, snapshot)
    if isinstance(held, Miss):
        return held
    filters = default_filters(step)
    if isinstance(filters, Miss):
        return filters
    name = step.custom_name if step.custom_name is not None else step.search
    read = read_parameters(step, snapshot)
    if isinstance(read, Miss):
        return read
    parameters: JSONObject = dict(read)
    body = template.json_object()
    body.pop(_DESCRIPTION, None)
    stamps = _Stamps.model_validate(body)
    body.update(
        {
            _CREATED: _stamped(stamps.created, step.created),
            _LAST_RUN: _stamped(stamps.last_run, step.created),
            "id": step.id,
            "ownerId": FAKE_USER_ID,
            "searchName": step.search,
            "recordClassName": step.record_type,
            "customName": name,
            "baseCustomName": name,
            "displayName": held.display_name,
            "shortDisplayName": held.short_display_name,
            "strategyId": step.strategy,
            "validation": {"level": level, "isValid": True},
            "searchConfig": {
                "wdkWeight": 0,
                "columnFilters": {},
                "filters": filters,
                "parameters": parameters,
            },
        }
    )
    if held.description is not None:
        body[_DESCRIPTION] = held.description
    return _sized(body, step, case, snapshot)


def members(root: int, case: CaseState) -> list[StepRecord]:
    step = case.steps[root]
    below = [step.primary, step.secondary]
    return [
        step,
        *(m for child in below if child is not None for m in members(child, case)),
    ]


def tree_json(root: int, case: CaseState) -> JSONObject:
    step = case.steps[root]
    tree: JSONObject = {"stepId": root}
    if step.primary is not None:
        tree["primaryInput"] = tree_json(step.primary, case)
    if step.secondary is not None:
        tree["secondaryInput"] = tree_json(step.secondary, case)
    return tree


def _first(root: int, case: CaseState) -> StepRecord:
    step = case.steps[root]
    while step.primary is not None:
        step = case.steps[step.primary]
    return step


def _summary(
    strategy: StrategyRecord, case: CaseState, snapshot: Snapshot, body: JSONObject
) -> JSONObject | Miss:
    root = case.steps[strategy.root]
    first = definition(_first(strategy.root, case), snapshot)
    if isinstance(first, Miss):
        return first
    stamps = _Stamps.model_validate(body)
    body.update(
        {
            _CREATED: _stamped(stamps.created, strategy.created),
            _LAST_MODIFIED: _stamped(stamps.last_modified, strategy.modified),
            _LAST_VIEWED: _stamped(stamps.last_viewed, strategy.modified),
            _RELEASE: str(snapshot.manifest.build),
            "strategyId": strategy.id,
            "name": strategy.name,
            "description": strategy.description,
            "isSaved": strategy.is_saved,
            "isPublic": strategy.is_public,
            "isDeleted": False,
            "isValid": True,
            "rootStepId": strategy.root,
            "recordClassName": root.record_type,
            "nameOfFirstStep": first.display_name,
            "leafAndTransformStepCount": sum(
                1
                for step in members(strategy.root, case)
                if step.form.kind != "combine"
            ),
        }
    )
    return body


def strategy_json(
    strategy: StrategyRecord, case: CaseState, snapshot: Snapshot
) -> Read | Miss:
    template = recorded(snapshot).template("GET", STRATEGY_READ, 200)
    if template is None:
        return Miss(reason="no recorded strategy read")
    for step in members(strategy.root, case):
        case.steps[step.id] = step.model_copy(update={"sized": True})
    body = _summary(strategy, case, snapshot, template.json_object())
    if isinstance(body, Miss):
        return body
    steps: JSONObject = {}
    slowest = 0.0
    for step in members(strategy.root, case):
        held = step_json(step, case, snapshot, "SEMANTIC")
        if isinstance(held, Miss):
            return held
        steps[str(step.id)] = held.body
        slowest = max(slowest, held.latency_ms)
    body.update(
        {
            "steps": steps,
            "stepTree": tree_json(strategy.root, case),
            _ESTIMATED_SIZE: -1,
        }
    )
    return Read(body=body, latency_ms=slowest)


def list_json(case: CaseState, snapshot: Snapshot) -> Read | Miss:
    template = recorded(snapshot).template("GET", STRATEGY_LIST, 200)
    if template is None:
        return Miss(reason="no recorded strategy list")
    held = sorted(
        (strategy for strategy in case.strategies.values() if not strategy.deleted),
        key=lambda strategy: strategy.modified,
        reverse=True,
    )
    items: list[JSONValue] = []
    slowest = 0.0
    for strategy in held:
        body = _summary(strategy, case, snapshot, template.first_item())
        if isinstance(body, Miss):
            return body
        item = _sized(body, case.steps[strategy.root], case, snapshot)
        if isinstance(item, Miss):
            return item
        items.append(item.body)
        slowest = max(slowest, item.latency_ms)
    return Read(body=items, latency_ms=slowest)
