from __future__ import annotations

from decimal import Decimal

from pydantic import (
    BaseModel,
    ConfigDict,
    NonNegativeInt,
    TypeAdapter,
    validate_call,
)
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.facts import FactStore, Leaf, Missing, OrthologRead
from veupathdb.testing.wire.bench.records import Counts
from veupathdb.testing.wire.bench.tree import (
    CombineNode,
    LeafNode,
    Node,
    Op,
    OrthologNode,
    ThresholdNode,
)

_NUMBER = TypeAdapter(Decimal)


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    bits: FrozenBitMap | None
    counts: Counts
    order: list[int] | None


def _outside_genes_of(
    kept: FrozenBitMap, other: FrozenBitMap, facts: FactStore
) -> FrozenBitMap:
    genes = facts.index.genes(other)
    return FrozenBitMap(i for i in kept if facts.index.record(i).gene not in genes)


def _combined(
    op: Op, left: FrozenBitMap, right: FrozenBitMap, facts: FactStore
) -> FrozenBitMap:
    match op:
        case "INTERSECT":
            return left & right
        case "UNION":
            return left | right
        case "MINUS":
            return _outside_genes_of(left, right, facts)
        case "RMINUS":
            return _outside_genes_of(right, left, facts)
        case "LONLY":
            return left
        case "RONLY":
            return right


def _source_genes(bits: FrozenBitMap, facts: FactStore) -> dict[str, str] | Missing:
    genes: dict[str, str] = {}
    for i in bits:
        organism = facts.organism(i)
        record = facts.index.record(i)
        if organism is None:
            return Missing(what=f"organism of transcript {record.transcript}")
        genes[record.gene] = organism
    return genes


def _unread(read: OrthologRead, facts: FactStore) -> Missing:
    if facts.cut(read):
        return Missing(what=f"ortholog read cut: {read.name()}")
    syntenic = "yes" if read.syntenic else "no"
    return Missing(
        what=f"orthologs from {read.source} to {read.target}, isSyntenic {syntenic}"
    )


def _image(
    bits: FrozenBitMap, node: OrthologNode, facts: FactStore
) -> FrozenBitMap | Missing:
    genes = _source_genes(bits, facts)
    if isinstance(genes, Missing):
        return genes
    image: list[int] = []
    for gene, source in sorted(genes.items()):
        for target in sorted(node.organisms):
            read = OrthologRead(source=source, target=target, syntenic=node.syntenic)
            targets = facts.relation(read, gene)
            if targets is None:
                return _unread(read, facts)
            image.extend(targets)
    return FrozenBitMap(image)


def _stored(key: str, facts: FactStore) -> Leaf | Missing:
    leaf = facts.leaf(key)
    return Missing(what=f"leaf {key}") if leaf is None else leaf


def _leaf_bits(key: str, facts: FactStore) -> FrozenBitMap | Missing:
    leaf = _stored(key, facts)
    if isinstance(leaf, Missing):
        return leaf
    if leaf.bits is None:
        return Missing(what=f"bits of leaf {key}")
    return leaf.bits


def _combine_bits(node: CombineNode, facts: FactStore) -> FrozenBitMap | Missing:
    left = _set(node.left, facts)
    if isinstance(left, Missing):
        return left
    right = _set(node.right, facts)
    if isinstance(right, Missing):
        return right
    return _combined(node.op, left, right, facts)


def _ortholog_bits(node: OrthologNode, facts: FactStore) -> FrozenBitMap | Missing:
    bits = _set(node.input, facts)
    if isinstance(bits, Missing):
        return bits
    return _image(bits, node, facts)


def _passes(i: int, node: ThresholdNode, facts: FactStore) -> bool | Missing:
    value = facts.attribute(i, node.column)
    if isinstance(value, Missing):
        return value
    if value is None:
        return False
    return node.low <= _NUMBER.validate_python(value) <= node.high


def _threshold_bits(node: ThresholdNode, facts: FactStore) -> FrozenBitMap | Missing:
    kept: list[int] = []
    for organism in sorted(node.organisms):
        universe = facts.transcripts_in(organism)
        if isinstance(universe, Missing):
            return universe
        for i in universe:
            passes = _passes(i, node, facts)
            if isinstance(passes, Missing):
                return passes
            if passes:
                kept.append(i)
    return FrozenBitMap(kept)


def _set(node: Node, facts: FactStore) -> FrozenBitMap | Missing:
    match node:
        case LeafNode():
            return _leaf_bits(node.key, facts)
        case CombineNode():
            return _combine_bits(node, facts)
        case OrthologNode():
            return _ortholog_bits(node, facts)
        case ThresholdNode():
            return _threshold_bits(node, facts)


def evaluate(node: Node, facts: FactStore) -> Answer | Missing:
    match node:
        case LeafNode():
            leaf = _stored(node.key, facts)
            if isinstance(leaf, Missing):
                return leaf
            return Answer(bits=leaf.bits, counts=leaf.counts, order=leaf.order)
        case CombineNode() | OrthologNode() | ThresholdNode():
            bits = _set(node, facts)
            if isinstance(bits, Missing):
                return bits
            return Answer(bits=bits, counts=facts.index.counts(bits), order=None)


@validate_call
def page(
    answer: Answer,
    offset: NonNegativeInt,
    num_records: NonNegativeInt,
    *,
    representative_only: bool,
) -> list[int] | Missing:
    if representative_only:
        return Missing(what="representative transcript view of the answer")
    if num_records == 0:
        return []
    if answer.order is None:
        return Missing(what="record order of the answer")
    return answer.order[offset : offset + num_records]
