from __future__ import annotations

from collections.abc import Callable
from typing import Literal

from pydantic import BaseModel, ConfigDict

from veupathdb.json_types import JSONObject
from veupathdb.testing.wire.bench.inventory import Shape, shape_of, slots_of
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.key import exchange_key

FamilyName = Literal["keyed", "state", "computed"]

STEP_ID_BASE = 200_000_001
STRATEGY_ID_BASE = 300_000_001
DATASET_ID_BASE = 400_000_001


class AnswerRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    host: str
    method: str
    path: str
    query: tuple[tuple[str, str], ...]
    body: bytes

    def key(self) -> str:
        return exchange_key(
            self.host, self.method, self.path, list(self.query), self.body
        )

    def shape(self) -> Shape:
        return shape_of(self.method, self.path)

    def slots(self) -> dict[str, str]:
        return slots_of(self.path, self.shape())


class Answered(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: int
    body: bytes
    content_type: str = ""
    set_cookies: tuple[str, ...] = ()


class Miss(BaseModel):
    model_config = ConfigDict(frozen=True)

    reason: str


class IdCounter:
    def __init__(self, base: int) -> None:
        self._next = base

    def next(self) -> int:
        taken = self._next
        self._next += 1
        return taken


class CaseState:
    def __init__(self, case: str) -> None:
        self.case = case
        self.step_ids = IdCounter(STEP_ID_BASE)
        self.strategy_ids = IdCounter(STRATEGY_ID_BASE)
        self.dataset_ids = IdCounter(DATASET_ID_BASE)
        self.steps: dict[int, JSONObject] = {}
        self.strategies: dict[int, JSONObject] = {}
        self.datasets: dict[int, list[str]] = {}


Family = Callable[[AnswerRequest, CaseState, Snapshot], Answered | Miss]
