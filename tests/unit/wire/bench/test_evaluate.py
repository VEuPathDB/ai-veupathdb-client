from collections.abc import Iterator
from pathlib import Path

import pytest
from pydantic import ValidationError
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.evaluate import Answer, evaluate, page
from veupathdb.testing.wire.bench.facts import FactStore, Leaf, Missing, Relation
from veupathdb.testing.wire.bench.records import Counts, RecordId
from veupathdb.testing.wire.bench.tree import (
    CombineNode,
    LeafNode,
    Op,
    OrthologNode,
)

_TOXO = "Toxoplasma gondii ME49"
_NEOSPORA = "Neospora caninum Liverpool"


@pytest.fixture
def store(tmp_path: Path) -> Iterator[FactStore]:
    with FactStore.open(tmp_path / "facts.sqlite") as facts:
        yield facts


def _add(store: FactStore, *records: tuple[str, str]) -> list[int]:
    return [
        store.index.add(RecordId(gene=gene, transcript=transcript, project="ToxoDB"))
        for gene, transcript in records
    ]


def _put_leaf(store: FactStore, key: str, indexes: list[int]) -> None:
    bits = FrozenBitMap(indexes)
    store.put_leaf(
        key,
        Leaf(
            search="GenesByTaxon",
            parameters={"organism": f'["{_TOXO}"]'},
            status=200,
            counts=store.index.counts(bits),
            bits=bits,
            order=indexes,
            ms=10.0,
        ),
    )


def _combine(op: Op, left: str, right: str) -> CombineNode:
    return CombineNode(op=op, left=LeafNode(key=left), right=LeafNode(key=right))


def _bits(answer: Answer | Missing) -> FrozenBitMap | None:
    assert type(answer) is Answer
    return answer.bits


def _counts(answer: Answer | Missing) -> Counts:
    assert type(answer) is Answer
    return answer.counts


def test_each_operator_combines_genes_and_keeps_input_transcripts(
    store: FactStore,
) -> None:
    _add(
        store,
        ("G1", "G1.1"),
        ("G1", "G1.2"),
        ("G2", "G2.1"),
        ("G3", "G3.1"),
        ("G4", "G4.1"),
    )
    _put_leaf(store, "left", [0, 2, 3])
    _put_leaf(store, "right", [1, 3, 4])
    expected: dict[Op, tuple[list[int], Counts]] = {
        "INTERSECT": ([3], Counts(total=1, display=1)),
        "UNION": ([0, 1, 2, 3, 4], Counts(total=5, display=4)),
        "MINUS": ([2], Counts(total=1, display=1)),
        "RMINUS": ([4], Counts(total=1, display=1)),
        "LONLY": ([0, 2, 3], Counts(total=3, display=3)),
        "RONLY": ([1, 3, 4], Counts(total=3, display=3)),
    }
    for op, (bits, counts) in expected.items():
        answer = evaluate(_combine(op, "left", "right"), store)
        assert answer == Answer(bits=FrozenBitMap(bits), counts=counts, order=None)


def test_a_multi_transcript_gene_counts_once(store: FactStore) -> None:
    left, right = _add(store, ("G1", "G1.1"), ("G1", "G1.2"))
    _put_leaf(store, "left", [left])
    _put_leaf(store, "right", [right])
    union = evaluate(_combine("UNION", "left", "right"), store)
    intersect = evaluate(_combine("INTERSECT", "left", "right"), store)
    minus = evaluate(_combine("MINUS", "left", "right"), store)
    rminus = evaluate(_combine("RMINUS", "left", "right"), store)
    assert _counts(union) == Counts(total=2, display=1)
    assert _counts(intersect) == Counts(total=0, display=0)
    assert _counts(minus) == Counts(total=0, display=0)
    assert _counts(rminus) == Counts(total=0, display=0)


def test_a_minus_drops_every_transcript_of_a_gene_the_other_side_holds(
    store: FactStore,
) -> None:
    _add(store, ("G1", "G1.1"), ("G1", "G1.2"), ("G1", "G1.3"), ("G2", "G2.1"))
    _put_leaf(store, "left", [0, 1, 3])
    _put_leaf(store, "right", [2])
    answer = evaluate(_combine("MINUS", "left", "right"), store)
    assert answer == Answer(
        bits=FrozenBitMap([3]), counts=Counts(total=1, display=1), order=None
    )


def test_an_empty_leaf_is_an_answer_not_a_miss(store: FactStore) -> None:
    _add(store, ("G1", "G1.1"), ("G2", "G2.1"))
    _put_leaf(store, "empty", [])
    _put_leaf(store, "full", [0, 1])
    alone = evaluate(LeafNode(key="empty"), store)
    assert alone == Answer(
        bits=FrozenBitMap(), counts=Counts(total=0, display=0), order=[]
    )
    combined = evaluate(_combine("INTERSECT", "empty", "full"), store)
    assert combined == Answer(
        bits=FrozenBitMap(), counts=Counts(total=0, display=0), order=None
    )


def test_a_count_only_leaf_cannot_be_combined(store: FactStore) -> None:
    _add(store, ("G1", "G1.1"))
    _put_leaf(store, "full", [0])
    store.put_leaf(
        "counted",
        Leaf(
            search="GenesWithSignalPeptide",
            parameters={},
            status=200,
            counts=Counts(total=117, display=116),
            bits=None,
            order=None,
            ms=10.0,
        ),
    )
    alone = evaluate(LeafNode(key="counted"), store)
    assert alone == Answer(bits=None, counts=Counts(total=117, display=116), order=None)
    combined = evaluate(_combine("UNION", "full", "counted"), store)
    assert combined == Missing(what="bits of leaf counted")


def test_an_unknown_leaf_is_a_miss(store: FactStore) -> None:
    _add(store, ("G1", "G1.1"))
    _put_leaf(store, "full", [0])
    assert evaluate(LeafNode(key="nowhere"), store) == Missing(what="leaf nowhere")
    combined = evaluate(_combine("MINUS", "full", "nowhere"), store)
    assert combined == Missing(what="leaf nowhere")


def _orthologs(
    syntenic: bool, organisms: frozenset[str], key: str = "input"
) -> OrthologNode:
    return OrthologNode(input=LeafNode(key=key), organisms=organisms, syntenic=syntenic)


def _seed_orthologs(store: FactStore) -> None:
    g1, _, g2, *_ = _add(
        store,
        ("G1", "G1.1"),
        ("G1", "G1.2"),
        ("G2", "G2.1"),
        ("H1", "H1.1"),
        ("H1", "H1.2"),
        ("H2", "H2.1"),
        ("N1", "N1.1"),
    )
    _put_leaf(store, "input", [g1, g2])
    store.put_relations(
        "G1",
        [
            Relation(target_gene="H1", organism=_TOXO, syntenic=True),
            Relation(target_gene="H2", organism=_TOXO, syntenic=False),
            Relation(target_gene="N1", organism=_NEOSPORA, syntenic=True),
        ],
    )
    store.put_relations("G2", [])
    store.put_universe(_TOXO)
    store.put_universe(_NEOSPORA)


def test_orthologs_restrict_to_the_target_organism_and_syntenic(
    store: FactStore,
) -> None:
    _seed_orthologs(store)
    toxo = frozenset({_TOXO})
    syntenic = evaluate(_orthologs(True, toxo), store)
    assert syntenic == Answer(
        bits=FrozenBitMap([3, 4]), counts=Counts(total=2, display=1), order=None
    )
    every = evaluate(_orthologs(False, toxo), store)
    assert _bits(every) == FrozenBitMap([3, 4, 5])
    both = evaluate(_orthologs(True, frozenset({_TOXO, _NEOSPORA})), store)
    assert _bits(both) == FrozenBitMap([3, 4, 6])


def test_an_ortholog_image_holds_every_transcript_of_a_target(
    store: FactStore,
) -> None:
    _seed_orthologs(store)
    _put_leaf(store, "other", [4])
    tree = CombineNode(
        op="INTERSECT",
        left=_orthologs(True, frozenset({_TOXO})),
        right=LeafNode(key="other"),
    )
    assert evaluate(tree, store) == Answer(
        bits=FrozenBitMap([4]), counts=Counts(total=1, display=1), order=None
    )


def test_an_unread_universe_is_a_miss(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        (g1, _, h12) = _add(store, ("G1", "G1.1"), ("H1", "H1.1"), ("H1", "H1.2"))
        _put_leaf(store, "input", [g1])
        _put_leaf(store, "other", [h12])
        store.put_relations(
            "G1", [Relation(target_gene="H1", organism=_TOXO, syntenic=True)]
        )
        tree = CombineNode(
            op="INTERSECT",
            left=_orthologs(False, frozenset({_TOXO})),
            right=LeafNode(key="other"),
        )
        assert evaluate(tree, store) == Missing(what=f"record universe of {_TOXO}")


def test_an_organism_no_row_names_needs_no_universe(store: FactStore) -> None:
    _seed_orthologs(store)
    answer = evaluate(
        _orthologs(True, frozenset({_TOXO, "Eimeria tenella Houghton"})), store
    )
    assert answer == Answer(
        bits=FrozenBitMap([3, 4]), counts=Counts(total=2, display=1), order=None
    )


def test_relations_of_a_gene_serve_any_of_its_transcripts(store: FactStore) -> None:
    _seed_orthologs(store)
    _put_leaf(store, "second", [1])
    answer = evaluate(_orthologs(True, frozenset({_TOXO}), "second"), store)
    assert _bits(answer) == FrozenBitMap([3, 4])


def test_orthologs_of_an_unread_gene_are_a_miss(store: FactStore) -> None:
    _seed_orthologs(store)
    (g3,) = _add(store, ("G3", "G3.1"))
    _put_leaf(store, "wider", [0, 2, g3])
    answer = evaluate(_orthologs(False, frozenset({_TOXO}), "wider"), store)
    assert answer == Missing(what="orthologs of gene G3")


def test_a_target_gene_with_no_records_is_a_miss(store: FactStore) -> None:
    (g1,) = _add(store, ("G1", "G1.1"))
    _put_leaf(store, "input", [g1])
    store.put_relations(
        "G1", [Relation(target_gene="H9", organism=_TOXO, syntenic=True)]
    )
    store.put_universe(_TOXO)
    answer = evaluate(_orthologs(False, frozenset({_TOXO})), store)
    assert answer == Missing(what="records of gene H9")


def test_a_gene_with_no_orthologs_gives_an_empty_answer(store: FactStore) -> None:
    (g1,) = _add(store, ("G1", "G1.1"))
    _put_leaf(store, "input", [g1])
    store.put_relations("G1", [])
    store.put_universe(_TOXO)
    answer = evaluate(_orthologs(False, frozenset({_TOXO})), store)
    assert answer == Answer(
        bits=FrozenBitMap(), counts=Counts(total=0, display=0), order=None
    )


def test_a_leaf_pages_in_its_stored_order(store: FactStore) -> None:
    _add(store, ("G1", "G1.1"), ("G2", "G2.1"), ("G3", "G3.1"))
    _put_leaf(store, "full", [2, 0, 1])
    answer = evaluate(LeafNode(key="full"), store)
    assert type(answer) is Answer
    assert page(answer, 0, 2, representative_only=False) == [2, 0]
    assert page(answer, 1, 1, representative_only=False) == [0]
    assert page(answer, 2, 5, representative_only=False) == [1]
    assert page(answer, 3, 1, representative_only=False) == []


def test_a_computed_node_cannot_be_paged(store: FactStore) -> None:
    _add(store, ("G1", "G1.1"), ("G2", "G2.1"))
    _put_leaf(store, "left", [0])
    _put_leaf(store, "right", [1])
    answer = evaluate(_combine("UNION", "left", "right"), store)
    assert type(answer) is Answer
    assert page(answer, 0, 1, representative_only=False) == Missing(
        what="record order of the answer"
    )
    assert page(answer, 0, 0, representative_only=False) == []


def test_a_page_refuses_negative_bounds(store: FactStore) -> None:
    _add(store, ("G1", "G1.1"))
    _put_leaf(store, "full", [0])
    answer = evaluate(LeafNode(key="full"), store)
    assert type(answer) is Answer
    with pytest.raises(ValidationError):
        page(answer, -1, 1, representative_only=False)
    with pytest.raises(ValidationError):
        page(answer, 0, -1, representative_only=False)


def test_a_tree_round_trips_through_json() -> None:
    tree = CombineNode(
        op="RMINUS",
        left=LeafNode(key="a"),
        right=OrthologNode(
            input=LeafNode(key="b"), organisms=frozenset({_TOXO}), syntenic=True
        ),
    )
    assert CombineNode.model_validate_json(tree.model_dump_json()) == tree


def test_a_representative_view_page_is_a_miss(store: FactStore) -> None:
    _add(store, ("G1", "G1.1"), ("G1", "G1.2"))
    _put_leaf(store, "full", [0, 1])
    answer = evaluate(LeafNode(key="full"), store)
    assert type(answer) is Answer
    assert page(answer, 0, 2, representative_only=True) == Missing(
        what="representative transcript view of the answer"
    )
    assert page(answer, 0, 2, representative_only=False) == [0, 1]
