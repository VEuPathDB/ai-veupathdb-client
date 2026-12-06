from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from veupathdb.testing.wire.bench.inventory import Shape, shape_of, slots_of
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.bench.tree import (
    CombineNode,
    LeafNode,
    Node,
    Op,
    OrthologNode,
    ThresholdNode,
)
from veupathdb.testing.wire.idmap import IdMap
from veupathdb.testing.wire.key import FAKE_USER_ID, exchange_key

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
    latency_ms: float = 0.0


class Sized(BaseModel):
    model_config = ConfigDict(frozen=True)

    size: int
    latency_ms: float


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


class LeafStep(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["leaf"] = "leaf"
    node: LeafNode | ThresholdNode

    def arity(self) -> int:
        return 0

    def built(self, inputs: list[Node]) -> Node:
        return self.node


class CombineStep(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["combine"] = "combine"
    op: Op

    def arity(self) -> int:
        return 2

    def built(self, inputs: list[Node]) -> Node:
        left, right = inputs
        return CombineNode(op=self.op, left=left, right=right)


class OrthologStep(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: Literal["orthologs"] = "orthologs"
    organisms: frozenset[str]
    syntenic: bool

    def arity(self) -> int:
        return 1

    def built(self, inputs: list[Node]) -> Node:
        (source,) = inputs
        return OrthologNode(
            input=source, organisms=self.organisms, syntenic=self.syntenic
        )


StepForm = Annotated[LeafStep | CombineStep | OrthologStep, Field(discriminator="kind")]


class StepRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    search: str
    record_type: str
    parameters: dict[str, str]
    custom_name: str | None
    form: StepForm
    strategy: int | None = None
    primary: int | None = None
    secondary: int | None = None
    sized: bool = False
    deleted: bool = False

    def inputs(self) -> list[int]:
        return [i for i in (self.primary, self.secondary) if i is not None]


class StrategyRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: int
    name: str
    description: str
    is_saved: bool
    is_public: bool
    root: int
    modified: int
    deleted: bool = False


class CaseState:
    def __init__(self, case: str) -> None:
        self.case = case
        self.step_ids = IdCounter(STEP_ID_BASE)
        self.strategy_ids = IdCounter(STRATEGY_ID_BASE)
        self.dataset_ids = IdCounter(DATASET_ID_BASE)
        self.writes = IdCounter(1)
        self.steps: dict[int, StepRecord] = {}
        self.strategies: dict[int, StrategyRecord] = {}
        self.datasets: dict[int, list[str]] = {}
        self.seeded = IdMap(FAKE_USER_ID)

    def reported(self, step_id: int) -> None:
        step = self.steps.get(step_id)
        if step is not None:
            self.steps[step_id] = step.model_copy(update={"sized": False})

    def node(self, step_id: int) -> Node | Miss:
        step = self.steps.get(step_id)
        if step is None or step.deleted:
            return Miss(reason=f"step {step_id} is not in the case")
        given = step.inputs()
        if len(given) != step.form.arity():
            return Miss(reason=f"step {step_id} has {len(given)} of its inputs")
        inputs: list[Node] = []
        for one in given:
            built = self.node(one)
            if isinstance(built, Miss):
                return built
            inputs.append(built)
        return step.form.built(inputs)


Family = Callable[[AnswerRequest, CaseState, Snapshot], Answered | Miss]
