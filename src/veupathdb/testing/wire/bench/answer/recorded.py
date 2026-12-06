from __future__ import annotations

import json
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict, TypeAdapter

from veupathdb.json_types import JSONObject, JSONValue
from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.bench.refusals import StepRefusals
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.bench.wdk_bodies import SearchData, SearchDefinition
from veupathdb.testing.wire.models import Exchange

_DEFINITION = "/record-types/{rt}/searches/{s}"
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


class Recorded:
    def __init__(self, snapshot: Snapshot) -> None:
        self._templates: dict[tuple[str, str, int], Template] = {}
        self.refusals = StepRefusals(
            snapshot.state,
            lambda exchange: snapshot.state.body(exchange) or b"",
            snapshot.record_types,
        )
        for exchange in snapshot.state:
            body = snapshot.state.body(exchange) or b""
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

    def template(self, method: str, template: str, status: int) -> Template | None:
        return self._templates.get((method, template, status))


_HELD: WeakKeyDictionary[Snapshot, Recorded] = WeakKeyDictionary()


def recorded(snapshot: Snapshot) -> Recorded:
    held = _HELD.get(snapshot)
    if held is None:
        held = _HELD[snapshot] = Recorded(snapshot)
    return held


def compact(value: JSONValue) -> bytes:
    return json.dumps(value, separators=(",", ":")).encode()
