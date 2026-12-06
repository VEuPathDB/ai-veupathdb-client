from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field

Op = Literal["INTERSECT", "UNION", "MINUS", "RMINUS", "LONLY", "RONLY"]


class LeafNode(BaseModel, frozen=True):
    kind: Literal["leaf"] = "leaf"
    key: str


class CombineNode(BaseModel, frozen=True):
    kind: Literal["combine"] = "combine"
    op: Op
    left: Node
    right: Node


class OrthologNode(BaseModel, frozen=True):
    kind: Literal["orthologs"] = "orthologs"
    input: Node
    organisms: frozenset[str]
    syntenic: bool


class ThresholdNode(BaseModel, frozen=True):
    kind: Literal["threshold"] = "threshold"
    search: str
    organisms: frozenset[str]
    column: str
    low: Decimal
    high: Decimal


Node = Annotated[
    LeafNode | CombineNode | OrthologNode | ThresholdNode,
    Field(discriminator="kind"),
]

CombineNode.model_rebuild()
OrthologNode.model_rebuild()
