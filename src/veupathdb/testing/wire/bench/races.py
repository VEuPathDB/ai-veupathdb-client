from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict, TypeAdapter

from veupathdb.testing.wire.bench.answer.judged import LIST, parsed, strategy_of
from veupathdb.testing.wire.bench.answer.state_json import STRATEGY_READ
from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.models import Exchange

RaceKind = Literal["order", "in_flight_delete"]
_DELETE = f"DELETE {STRATEGY_READ}"


class Race(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    cassette: str
    seq: int
    kind: RaceKind


RACES: TypeAdapter[list[Race]] = TypeAdapter(list[Race])


def _kind(exchange: Exchange) -> str:
    return shape_of(exchange.method, exchange.path).kind


def _shows(
    exchange: Exchange, strategy: str, body: Callable[[Exchange], bytes]
) -> bool:
    match parsed(body(exchange)):
        case list() as listed:
            return any(strategy_of(item) == strategy for item in listed)
        case _:
            return True


def deleted_in_flight(
    exchanges: Sequence[Exchange], seq: int, body: Callable[[Exchange], bytes]
) -> str | None:
    at = next((i for i, one in enumerate(exchanges) if one.seq == seq), None)
    if at is None or at == 0:
        return None
    before = exchanges[at - 1]
    if _kind(before) != _DELETE or not before.succeeded():
        return None
    strategy = before.path.rsplit("/", 1)[1]
    later = [one for one in exchanges[at + 1 :] if _kind(one) == LIST and one.ok()]
    if any(_shows(one, strategy, body) for one in later):
        return None
    return strategy
