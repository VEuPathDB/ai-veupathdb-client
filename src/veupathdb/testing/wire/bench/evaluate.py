from __future__ import annotations

from pydantic import BaseModel, ConfigDict, NonNegativeInt, validate_call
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


def _targets(gene: str, node: OrthologNode, facts: FactStore) -> list[int] | Missing:
    relations = facts.relation(gene)
    if relations is None:
        return Missing(what=f"orthologs of gene {gene}")
    targets: list[int] = []
    for relation in relations:
        if relation.organism not in node.organisms:
            continue
        if node.syntenic and not relation.syntenic:
            continue
        if not facts.universe_read(relation.organism):
            return Missing(what=f"record universe of {relation.organism}")
        transcripts = facts.index.transcripts_of(relation.target_gene)
        if not transcripts:
            return Missing(what=f"records of gene {relation.target_gene}")
        targets.extend(transcripts)
    return targets


def _image(
    bits: FrozenBitMap, node: OrthologNode, facts: FactStore
) -> FrozenBitMap | Missing:
    image: list[int] = []
    for gene in sorted(facts.index.genes(bits)):
        targets = _targets(gene, node, facts)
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
    return _combined(node.op, left, right, facts)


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
    match node:
        case LeafNode():
            leaf = _stored(node.key, facts)
            if isinstance(leaf, Missing):
                return leaf
            return Answer(bits=leaf.bits, counts=leaf.counts, order=leaf.order)
        case CombineNode() | OrthologNode():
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
