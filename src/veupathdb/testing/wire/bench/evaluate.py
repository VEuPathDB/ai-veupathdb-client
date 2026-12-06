from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, NonNegativeInt, validate_call
from pyroaring import AbstractBitMap, FrozenBitMap

from veupathdb.testing.wire.bench.facts import FactStore, Leaf, Missing, OrthologRead
from veupathdb.testing.wire.bench.records import Counts
from veupathdb.testing.wire.bench.tree import (
    CombineNode,
    IdListNode,
    LeafNode,
    Node,
    Op,
    OrthologNode,
    ThresholdNode,
    column_value,
    leaf_keys,
)


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    bits: FrozenBitMap | None
    counts: Counts
    order: list[int] | Missing


COLLATION_TIE = Missing(
    what="record order under the site collation: two primary keys fold alike"
)
_TWO_GENES = Missing(what="record order of an input that names two genes")


def collated_order(bits: AbstractBitMap, facts: FactStore) -> list[int] | Missing:
    ranked = facts.index.primary_key_order(bits)
    return COLLATION_TIE if ranked is None else ranked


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


def unread_pair(read: OrthologRead, facts: FactStore) -> Missing:
    state = "cut" if facts.cut(read) else "missing"
    return Missing(what=f"ortholog read {state}: {read.name()}")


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
                return unread_pair(read, facts)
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
    return node.passes(column_value(value))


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


class _Listed(BaseModel):
    model_config = ConfigDict(frozen=True)

    reached: frozenset[int]
    order: list[int] | Missing


def _gene_transcripts(gene: str, facts: FactStore) -> list[int] | Missing:
    held = facts.index.transcripts_of(gene)
    organisms = {facts.organism(i) for i in held}
    if not held or len(organisms) != 1:
        return Missing(what=f"organism of gene {gene}")
    (organism,) = organisms
    if organism is None:
        return Missing(what=f"organism of gene {gene}")
    if not facts.universe_read(organism):
        return Missing(what=f"record universe of {organism}")
    return held


def _element(element: str, facts: FactStore) -> list[int] | Missing:
    genes = sorted(facts.index.genes_named(element) | set(facts.alias_genes(element)))
    reached = facts.index.transcripts_named(element)
    if not genes and not reached:
        return Missing(what=f"id {element} is neither a current id nor an alias")
    for gene in genes:
        held = _gene_transcripts(gene, facts)
        if isinstance(held, Missing):
            return held
        reached.extend(held)
    return reached


def _listed(node: IdListNode, facts: FactStore) -> _Listed | Missing:
    if not facts.site_ids_read():
        return Missing(
            what="the record universes and alias tables of the site are not all read"
        )
    seen: set[int] = set()
    order: list[int] | Missing = []
    for element in node.ids:
        reached = _element(element, facts)
        if isinstance(reached, Missing):
            return reached
        new = FrozenBitMap(set(reached) - seen)
        seen.update(new)
        if len(facts.index.genes(new)) > 1:
            order = _TWO_GENES
        match (order, collated_order(new, facts)):
            case (list(), list() as ranked):
                order.extend(ranked)
            case (list(), Missing() as tied):
                order = tied
            case _:
                pass
    return _Listed(reached=frozenset(seen), order=order)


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
        case IdListNode():
            listed = _listed(node, facts)
            if isinstance(listed, Missing):
                return listed
            return FrozenBitMap(listed.reached)


def computed(node: Node | Missing) -> bool:
    match node:
        case CombineNode() | OrthologNode() | ThresholdNode():
            return True
        case _:
            return False


def evaluate(node: Node, facts: FactStore) -> Answer | Missing:
    match node:
        case LeafNode():
            leaf = _stored(node.key, facts)
            if isinstance(leaf, Missing):
                return leaf
            unread = Missing(what=f"record order of leaf {node.key}")
            order = unread if leaf.order is None else leaf.order
            return Answer(bits=leaf.bits, counts=leaf.counts, order=order)
        case IdListNode():
            listed = _listed(node, facts)
            if isinstance(listed, Missing):
                return listed
            reached = FrozenBitMap(listed.reached)
            return Answer(
                bits=reached, counts=facts.index.counts(reached), order=listed.order
            )
        case CombineNode() | OrthologNode() | ThresholdNode():
            bits = _set(node, facts)
            if isinstance(bits, Missing):
                return bits
            return Answer(
                bits=bits,
                counts=facts.index.counts(bits),
                order=collated_order(bits, facts),
            )


def latency_ms(node: Node, facts: FactStore) -> float:
    leaves = (facts.leaf(key) for key in leaf_keys(node))
    return max((leaf.ms for leaf in leaves if leaf is not None), default=0.0)


@validate_call
def page(
    order: Sequence[int], offset: NonNegativeInt, num_records: NonNegativeInt
) -> list[int]:
    return list(order[offset : offset + num_records])
