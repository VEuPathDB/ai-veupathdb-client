from __future__ import annotations

import json
from collections.abc import Callable, Iterable, Mapping

from pydantic import BaseModel, ConfigDict, ValidationError

from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.bench.wdk_bodies import (
    TRANSCRIPT,
    TRANSCRIPT_BOOLEAN,
    StepCreate,
)
from veupathdb.testing.wire.models import Exchange

_STEPS = "/users/{u}/steps"
_REPLAYED = frozenset({400, 422})
_REFUSED = range(400, 500)
_ACCEPTED = range(200, 300)


class RefusalConflictError(ValueError):
    pass


class Refused(BaseModel):
    model_config = ConfigDict(frozen=True)

    exchange: Exchange
    body: bytes


def record_type_of(search: str, record_types: Mapping[str, str]) -> str | None:
    if search == TRANSCRIPT_BOOLEAN:
        return TRANSCRIPT
    return record_types.get(search)


def _key(record_type: str, search: str, parameters: dict[str, str]) -> str:
    return json.dumps([record_type, search, parameters], sort_keys=True)


class StepRefusals:
    def __init__(
        self,
        exchanges: Iterable[Exchange],
        body: Callable[[Exchange], bytes],
        record_types: Mapping[str, str],
    ) -> None:
        self._refused: dict[str, list[Refused]] = {}
        accepted: set[str] = set()
        for exchange in exchanges:
            shape = shape_of(exchange.method, exchange.path)
            if (shape.method, shape.template) != ("POST", _STEPS):
                continue
            try:
                sent = StepCreate.model_validate_json(exchange.request_bytes())
            except ValidationError:
                continue
            record_type = record_type_of(sent.search_name, record_types) or ""
            key = _key(record_type, sent.search_name, sent.search_config.parameters)
            if exchange.status in _REFUSED:
                held = Refused(exchange=exchange, body=body(exchange))
                self._refused.setdefault(key, []).append(held)
            elif exchange.status in _ACCEPTED:
                accepted.add(key)
        both = sorted(accepted & self._refused.keys())
        if both:
            message = f"a step create is both accepted and refused: {both[0]}"
            raise RefusalConflictError(message)

    def answer(
        self, record_type: str, search: str, parameters: dict[str, str]
    ) -> Refused | str | None:
        held = self._refused.get(_key(record_type, search, parameters))
        if held is None:
            return None
        if len({(one.exchange.status, one.body) for one in held}) > 1:
            return f"the recorded refusals of {record_type} {search} disagree"
        status = held[0].exchange.status
        if status not in _REPLAYED:
            return f"a recorded {status} for {record_type} {search} is not a search refusal"
        return held[0]
