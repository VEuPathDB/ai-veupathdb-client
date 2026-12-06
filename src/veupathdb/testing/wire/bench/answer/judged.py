from __future__ import annotations

import json
from collections.abc import Mapping
from types import MappingProxyType

from veupathdb.json_types import JSONValue
from veupathdb.testing.wire.bench.answer.account import (
    PERMISSIONS,
    STUDIES,
    without_user_studies,
)
from veupathdb.testing.wire.bench.shapes import field_shape
from veupathdb.testing.wire.bench.wdk_bodies import is_step_input
from veupathdb.testing.wire.idmap import DATASETS, IdMap
from veupathdb.testing.wire.key import FAKE_USER_ID
from veupathdb.testing.wire.models import STEPS, STRATEGIES

LIST = "GET /users/{u}/strategies"
_ACCOUNT_COPIED = frozenset(
    {
        "createdTime",
        "lastModified",
        "lastRunTime",
        "lastViewed",
        "signature",
        "author",
        "organization",
    }
)
_STEP_KEYS = frozenset({"id", "stepId", "rootStepId"})
_STRATEGY_KEY = "strategyId"
_STEPS_KEY = "steps"
_PARAMETERS_KEY = "parameters"
ACCOUNT_LISTINGS = frozenset({f"GET {PERMISSIONS}", f"GET {STUDIES}"})
CREATED: Mapping[str, str] = MappingProxyType(
    {
        "POST /users/{u}/steps": STEPS,
        "POST /users/{u}/strategies": STRATEGIES,
        "POST /users/{u}/datasets": DATASETS,
    }
)


def parsed(body: bytes) -> JSONValue | None:
    try:
        parsed: JSONValue = json.loads(body)
    except ValueError:
        return None
    return parsed


def _minted(ids: IdMap, kind: str, value: JSONValue) -> JSONValue:
    match value:
        case bool():
            return value
        case int():
            return int(ids.minted(kind, str(value)))
        case str():
            return ids.minted(kind, value)
        case _:
            return value


def _parameter(ids: IdMap, name: str, value: JSONValue) -> JSONValue:
    kind = STEPS if is_step_input(name) else DATASETS
    return _minted(ids, kind, value)


def _field(ids: IdMap, key: str, item: JSONValue) -> JSONValue:
    if key in _ACCOUNT_COPIED:
        return field_shape(item)
    if key in _STEP_KEYS:
        return _minted(ids, STEPS, item)
    if key == _STRATEGY_KEY:
        return _minted(ids, STRATEGIES, item)
    match item:
        case dict() if key == _STEPS_KEY:
            return {
                ids.minted(STEPS, name): _derived(ids, one)
                for name, one in item.items()
            }
        case dict() if key == _PARAMETERS_KEY:
            return {name: _parameter(ids, name, one) for name, one in item.items()}
        case _:
            return _derived(ids, item)


def _derived(ids: IdMap, value: JSONValue | None) -> JSONValue | None:
    match value:
        case dict():
            return {key: _field(ids, key, item) for key, item in value.items()}
        case list():
            return [_derived(ids, item) for item in value]
        case _:
            return value


def _created_item(ids: IdMap, item: JSONValue) -> bool:
    match item:
        case {"strategyId": int() | str() as held}:
            return ids.knows(STRATEGIES, str(held))
        case _:
            return False


def _created(ids: IdMap, value: JSONValue | None) -> JSONValue | None:
    match value:
        case list():
            return [item for item in value if _created_item(ids, item)]
        case _:
            return value


def _minted_id(ids: IdMap, kind: str, value: JSONValue | None) -> JSONValue | None:
    match value:
        case dict() if "id" in value:
            return {**value, "id": _minted(ids, CREATED[kind], value["id"])}
        case _:
            return value


def state_same(kind: str, mine: bytes, theirs: bytes, ids: IdMap) -> bool:
    if kind in ACCOUNT_LISTINGS:
        theirs = without_user_studies(kind.split(" ", 1)[1], theirs)
    ours, held = parsed(mine), parsed(theirs)
    if ours is None and held is None:
        return mine == theirs
    if kind == LIST:
        held = _created(ids, held)
    if kind in CREATED:
        return _minted_id(IdMap(FAKE_USER_ID), kind, ours) == _minted_id(
            ids, kind, held
        )
    return _derived(IdMap(FAKE_USER_ID), ours) == _derived(ids, held)


def list_reordered(mine: bytes, theirs: bytes, ids: IdMap) -> bool:
    ours = _derived(IdMap(FAKE_USER_ID), parsed(mine))
    held = _derived(ids, _created(ids, parsed(theirs)))
    match (ours, held):
        case (list(), list()):
            return ours != held and sorted(ours, key=json.dumps) == sorted(
                held, key=json.dumps
            )
        case _:
            return False


def _strategy_of(item: JSONValue) -> str | None:
    match item:
        case {"strategyId": int() | str() as held}:
            return str(held)
        case _:
            return None


def list_without(mine: bytes, theirs: bytes, ids: IdMap, deleted: str) -> bool:
    match parsed(theirs):
        case list() as held if any(_strategy_of(one) == deleted for one in held):
            kept = [one for one in held if _strategy_of(one) != deleted]
            return _derived(IdMap(FAKE_USER_ID), parsed(mine)) == _derived(
                ids, _created(ids, kept)
            )
        case _:
            return False
