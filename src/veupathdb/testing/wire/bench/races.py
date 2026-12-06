from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.models import Exchange

RaceKind = Literal["order", "in_flight_delete"]
_DELETE = "DELETE /users/{u}/strategies/{id}"
_LIST = "GET /users/{u}/strategies"
_DONE = range(200, 300)
_OK = 200


class Race(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    cassette: str
    seq: int
    kind: RaceKind


RACES: TypeAdapter[list[Race]] = TypeAdapter(list[Race])


class _Listed(BaseModel):
    model_config = ConfigDict(extra="ignore")

    strategy_id: int = Field(alias="strategyId")


_LISTED: TypeAdapter[list[_Listed]] = TypeAdapter(list[_Listed])


def _kind(exchange: Exchange) -> str:
    shape = shape_of(exchange.method, exchange.path)
    return f"{shape.method} {shape.template}"


def _shows(
    exchange: Exchange, strategy: str, body: Callable[[Exchange], bytes]
) -> bool:
    try:
        listed = _LISTED.validate_json(body(exchange))
    except ValidationError:
        return True
    return any(str(item.strategy_id) == strategy for item in listed)


def deleted_in_flight(
    exchanges: Sequence[Exchange], seq: int, body: Callable[[Exchange], bytes]
) -> str | None:
    at = next((i for i, one in enumerate(exchanges) if one.seq == seq), None)
    if at is None or at == 0:
        return None
    before = exchanges[at - 1]
    if _kind(before) != _DELETE or before.status not in _DONE:
        return None
    strategy = before.path.rsplit("/", 1)[1]
    later = [
        one for one in exchanges[at + 1 :] if _kind(one) == _LIST and one.status == _OK
    ]
    if any(_shows(one, strategy, body) for one in later):
        return None
    return strategy
