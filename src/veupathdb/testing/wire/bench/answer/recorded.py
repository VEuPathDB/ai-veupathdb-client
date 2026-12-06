from __future__ import annotations

import json
from collections.abc import Mapping
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict, TypeAdapter, ValidationError

from veupathdb.json_types import JSONObject, JSONValue
from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.bench.wdk_bodies import (
    TRANSCRIPT,
    TRANSCRIPT_BOOLEAN,
    SearchData,
    SearchDefinition,
    StepCreate,
)
from veupathdb.testing.wire.models import Exchange

_DEFINITION = "/record-types/{rt}/searches/{s}"
_STEPS = "/users/{u}/steps"
_REFUSED = range(400, 500)
_ACCEPTED = range(200, 300)
_EMPTY = frozenset({b"", b"[]"})
_NO_CONTENT = 204
_JSON: TypeAdapter[JSONValue] = TypeAdapter(JSONValue)
_OBJECT: TypeAdapter[JSONObject] = TypeAdapter(JSONObject)
_ITEMS: TypeAdapter[list[JSONObject]] = TypeAdapter(list[JSONObject])


class Template(BaseModel):
    model_config = ConfigDict(frozen=True)

    exchange: Exchange
    body: bytes

    def parsed(self) -> JSONValue:
        return _JSON.validate_json(self.body)

    def json_object(self) -> JSONObject:
        return _OBJECT.validate_python(self.parsed())

    def first_item(self) -> JSONObject:
        return _ITEMS.validate_python(self.parsed())[0]

    def recorded_id(self) -> str:
        return self.exchange.path.rstrip("/").rsplit("/", 1)[-1]


def record_type_of(search: str, record_types: Mapping[str, str]) -> str | None:
    if search == TRANSCRIPT_BOOLEAN:
        return TRANSCRIPT
    return record_types.get(search)


def _refused_key(record_type: str, search: str, parameters: dict[str, str]) -> str:
    return json.dumps([record_type, search, parameters], sort_keys=True)


class Disagreeing(BaseModel):
    model_config = ConfigDict(frozen=True)

    record_type: str
    search: str


class Recorded:
    def __init__(self, snapshot: Snapshot) -> None:
        self._templates: dict[tuple[str, str, int], Template] = {}
        self._refusals: dict[str, list[Template]] = {}
        self._accepted: set[str] = set()
        self._record_types = snapshot.record_types
        for exchange in snapshot.state:
            body = snapshot.state.body(exchange) or b""
            self._create(exchange, body)
            if body.strip() in _EMPTY and exchange.status != _NO_CONTENT:
                continue
            shape = shape_of(exchange.method, exchange.path)
            key = (shape.method, shape.template, exchange.status)
            self._templates[key] = Template(exchange=exchange, body=body)
        self.definitions: dict[str, SearchData] = {}
        for exchange in snapshot.keyed:
            shape = shape_of(exchange.method, exchange.path)
            if (shape.method, shape.template, exchange.status) != (
                "GET",
                _DEFINITION,
                200,
            ):
                continue
            held = SearchDefinition.model_validate_json(snapshot.keyed.body(exchange))
            self.definitions[held.search_data.url_segment] = held.search_data

    def _create(self, exchange: Exchange, body: bytes) -> None:
        shape = shape_of(exchange.method, exchange.path)
        if (shape.method, shape.template) != ("POST", _STEPS):
            return
        try:
            sent = StepCreate.model_validate_json(exchange.request_bytes())
        except ValidationError:
            return
        record_type = record_type_of(sent.search_name, self._record_types) or ""
        key = _refused_key(record_type, sent.search_name, sent.search_config.parameters)
        if exchange.status in _REFUSED:
            held = Template(exchange=exchange, body=body)
            self._refusals.setdefault(key, []).append(held)
        elif exchange.status in _ACCEPTED:
            self._accepted.add(key)

    def template(self, method: str, template: str, status: int) -> Template | None:
        return self._templates.get((method, template, status))

    def refusal(
        self, record_type: str, search: str, parameters: dict[str, str]
    ) -> Template | Disagreeing | None:
        key = _refused_key(record_type, search, parameters)
        if key in self._accepted or key not in self._refusals:
            return None
        answers = {(one.exchange.status, one.body) for one in self._refusals[key]}
        if len(answers) > 1:
            return Disagreeing(record_type=record_type, search=search)
        return self._refusals[key][0]


_HELD: WeakKeyDictionary[Snapshot, Recorded] = WeakKeyDictionary()


def recorded(snapshot: Snapshot) -> Recorded:
    held = _HELD.get(snapshot)
    if held is None:
        held = _HELD[snapshot] = Recorded(snapshot)
    return held


def compact(value: JSONValue) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()
