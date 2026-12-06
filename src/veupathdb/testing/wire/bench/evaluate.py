from __future__ import annotations

from collections.abc import Iterable

from pydantic import BaseModel, ConfigDict
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.facts import FactStore, Leaf, Missing
from veupathdb.testing.wire.bench.records import Counts
from veupathdb.testing.wire.bench.tree import (
    CombineNode,
    LeafNode,
    Node,
    Op,
    OrthologNode,
)


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    bits: FrozenBitMap | None
    counts: Counts
    order: list[int] | None


def _combined(op: Op, left: FrozenBitMap, right: FrozenBitMap) -> FrozenBitMap:
    match op:
        case "INTERSECT":
            return left & right
        case "UNION":
            return left | right
        case "MINUS":
            return left - right
        case "RMINUS":
            return right - left


def _targets(
    gene: str, records: Iterable[int], node: OrthologNode, facts: FactStore
) -> list[int] | Missing:
    for source in records:
        relations = facts.relation(source)
        if relations is None:
            continue
        targets: list[int] = []
        for relation in relations:
            if node.syntenic and not relation.syntenic:
                continue
            organism = facts.attribute(relation.target, "organism")
            if isinstance(organism, Missing):
                return organism
            if organism in node.organisms:
                targets.append(relation.target)
        return targets
    return Missing(what=f"orthologs of gene {gene}")


def _image(
    bits: FrozenBitMap, node: OrthologNode, facts: FactStore
) -> FrozenBitMap | Missing:
    sources: dict[str, list[int]] = {}
    for i in bits:
        sources.setdefault(facts.index.record(i).gene, []).append(i)
    image: list[int] = []
    for gene, records in sources.items():
        targets = _targets(gene, records, node, facts)
        if isinstance(targets, Missing):
            return targets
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
    return _combined(node.op, left, right)


def _ortholog_bits(node: OrthologNode, facts: FactStore) -> FrozenBitMap | Missing:
    bits = _set(node.input, facts)
    if isinstance(bits, Missing):
        return bits
    return _image(bits, node, facts)


def _set(node: Node, facts: FactStore) -> FrozenBitMap | Missing:
    match node:
        case LeafNode():
            return _leaf_bits(node.key, facts)
        case CombineNode():
            return _combine_bits(node, facts)
        case OrthologNode():
            return _ortholog_bits(node, facts)


def evaluate(node: Node, facts: FactStore) -> Answer | Missing:
    if isinstance(node, LeafNode):
        leaf = _stored(node.key, facts)
        if isinstance(leaf, Missing):
            return leaf
        return Answer(bits=leaf.bits, counts=leaf.counts, order=leaf.order)
    bits = _set(node, facts)
    if isinstance(bits, Missing):
        return bits
    return Answer(bits=bits, counts=facts.index.counts(bits), order=None)


def page(answer: Answer, offset: int, num_records: int) -> list[int] | Missing:
    if num_records == 0:
        return []
    if answer.order is None:
        return Missing(what="record order of the answer")
    return answer.order[offset : offset + num_records]
