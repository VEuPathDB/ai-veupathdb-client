from __future__ import annotations

from decimal import Decimal
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, Field, TypeAdapter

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


ThresholdColumn = Literal["tm_count", "exon_count", "gene_exon_count"]
THRESHOLD_COLUMNS: frozenset[str] = frozenset(get_args(ThresholdColumn))
_COLUMN_VALUE: TypeAdapter[Decimal | None] = TypeAdapter(Decimal | None)


def column_value(value: str | None) -> Decimal | None:
    return _COLUMN_VALUE.validate_python(value)


class ThresholdNode(BaseModel, frozen=True):
    kind: Literal["threshold"] = "threshold"
    key: str
    search: str
    organisms: frozenset[str]
    column: ThresholdColumn
    low: Decimal
    high: Decimal

    def passes(self, value: Decimal | None) -> bool:
        return value is not None and self.low <= value <= self.high


class IdListNode(BaseModel, frozen=True):
    kind: Literal["id_list"] = "id_list"
    key: str
    ids: tuple[str, ...]


Node = Annotated[
    LeafNode | CombineNode | OrthologNode | ThresholdNode | IdListNode,
    Field(discriminator="kind"),
]


def leaf_keys(node: Node) -> list[str]:
    match node:
        case LeafNode(key=key) | ThresholdNode(key=key) | IdListNode(key=key):
            return [key]
        case CombineNode(left=left, right=right):
            return [*leaf_keys(left), *leaf_keys(right)]
        case OrthologNode(input=source):
            return leaf_keys(source)


CombineNode.model_rebuild()
OrthologNode.model_rebuild()
