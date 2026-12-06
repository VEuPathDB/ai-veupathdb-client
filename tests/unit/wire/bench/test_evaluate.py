from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.evaluate import Answer, evaluate, latency_ms, page
from veupathdb.testing.wire.bench.facts import (
    FactStore,
    Leaf,
    Missing,
    OrthologRead,
    Relation,
    UniverseRecord,
)
from veupathdb.testing.wire.bench.records import Counts, RecordId
from veupathdb.testing.wire.bench.tree import (
    CombineNode,
    IdListNode,
    LeafNode,
    Op,
    OrthologNode,
    ThresholdColumn,
    ThresholdNode,
)

_TOXO = "Toxoplasma gondii ME49"
_NEOSPORA = "Neospora caninum Liverpool"
_HAMMONDIA = "Hammondia hammondi strain H.H.34"
_EIMERIA = "Eimeria tenella Houghton"


COLLATION_TIE = Missing(
    what="record order under the site collation: two primary keys fold alike"
)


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
        assert answer == Answer(bits=FrozenBitMap(bits), counts=counts, order=bits)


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
        bits=FrozenBitMap([3]), counts=Counts(total=1, display=1), order=[3]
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
        bits=FrozenBitMap(), counts=Counts(total=0, display=0), order=[]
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
    assert alone == Answer(
        bits=None,
        counts=Counts(total=117, display=116),
        order=Missing(what="record order of leaf counted"),
    )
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


def _placed(store: FactStore, organism: str, *records: tuple[str, str]) -> list[int]:
    store.put_universe(
        [organism],
        [
            UniverseRecord(
                id=RecordId(gene=gene, transcript=transcript, project="ToxoDB"),
                organism=organism,
            )
            for gene, transcript in records
        ],
    )
    return [_index(store, transcript) for _, transcript in records]


def _read(
    store: FactStore, source: str, target: str, syntenic: bool, *rows: tuple[str, int]
) -> None:
    store.put_relations(
        OrthologRead(source=source, target=target, syntenic=syntenic),
        [Relation(gene=gene, target=i) for gene, i in rows],
    )


def _seed_orthologs(store: FactStore) -> dict[str, int]:
    names = ["G1.1", "G1.2", "G2.1", "P1.1", "H1.1", "H1.2", "H2.1", "N1.1"]
    indexes = _placed(
        store, _TOXO, ("G1", "G1.1"), ("G1", "G1.2"), ("G2", "G2.1"), ("P1", "P1.1")
    )
    indexes += _placed(
        store, _HAMMONDIA, ("H1", "H1.1"), ("H1", "H1.2"), ("H2", "H2.1")
    )
    indexes += _placed(store, _NEOSPORA, ("N1", "N1.1"))
    at = dict(zip(names, indexes, strict=True))
    _put_leaf(store, "input", [at["G1.1"], at["G2.1"]])
    _read(
        store,
        _TOXO,
        _TOXO,
        False,
        ("G1", at["G1.1"]),
        ("G1", at["P1.1"]),
        ("G2", at["G2.1"]),
    )
    _read(
        store,
        _TOXO,
        _HAMMONDIA,
        False,
        ("G1", at["H1.1"]),
        ("G1", at["H2.1"]),
        ("G2", at["H2.1"]),
    )
    _read(store, _TOXO, _HAMMONDIA, True, ("G1", at["H1.1"]))
    _read(store, _TOXO, _NEOSPORA, False, ("G1", at["N1.1"]))
    return at


def test_a_self_pair_returns_the_input_genes_stored_transcripts(
    store: FactStore,
) -> None:
    at = _seed_orthologs(store)
    answer = evaluate(_orthologs(False, frozenset({_TOXO})), store)
    assert answer == Answer(
        bits=FrozenBitMap([at["G1.1"], at["P1.1"], at["G2.1"]]),
        counts=Counts(total=3, display=3),
        order=[at["G1.1"], at["G2.1"], at["P1.1"]],
    )


def test_an_image_holds_only_the_stored_target_transcripts(store: FactStore) -> None:
    at = _seed_orthologs(store)
    answer = evaluate(_orthologs(False, frozenset({_HAMMONDIA})), store)
    assert answer == Answer(
        bits=FrozenBitMap([at["H1.1"], at["H2.1"]]),
        counts=Counts(total=2, display=2),
        order=[at["H1.1"], at["H2.1"]],
    )


def test_an_image_is_the_union_over_target_organisms(store: FactStore) -> None:
    at = _seed_orthologs(store)
    answer = evaluate(_orthologs(False, frozenset({_HAMMONDIA, _NEOSPORA})), store)
    assert _bits(answer) == FrozenBitMap([at["H1.1"], at["H2.1"], at["N1.1"]])


def test_a_syntenic_image_comes_only_from_its_own_read(store: FactStore) -> None:
    at = _seed_orthologs(store)
    syntenic = evaluate(_orthologs(True, frozenset({_HAMMONDIA})), store)
    assert _bits(syntenic) == FrozenBitMap([at["H1.1"]])
    unread = evaluate(_orthologs(True, frozenset({_NEOSPORA})), store)
    assert unread == Missing(
        what=f"ortholog read missing: {_TOXO} -> {_NEOSPORA} syntenic=yes"
    )


def test_an_organism_pair_that_was_not_read_is_a_miss(store: FactStore) -> None:
    _seed_orthologs(store)
    answer = evaluate(_orthologs(False, frozenset({_HAMMONDIA, _EIMERIA})), store)
    assert answer == Missing(
        what=f"ortholog read missing: {_TOXO} -> {_EIMERIA} syntenic=no"
    )


def test_an_input_gene_of_another_organism_needs_its_own_read(
    store: FactStore,
) -> None:
    at = _seed_orthologs(store)
    _put_leaf(store, "mixed", [at["G1.1"], at["N1.1"]])
    answer = evaluate(_orthologs(False, frozenset({_HAMMONDIA}), "mixed"), store)
    assert answer == Missing(
        what=f"ortholog read missing: {_NEOSPORA} -> {_HAMMONDIA} syntenic=no"
    )


def test_any_transcript_of_an_input_gene_brings_the_genes_image(
    store: FactStore,
) -> None:
    at = _seed_orthologs(store)
    _put_leaf(store, "second", [at["G1.2"]])
    answer = evaluate(_orthologs(True, frozenset({_HAMMONDIA}), "second"), store)
    assert _bits(answer) == FrozenBitMap([at["H1.1"]])


def test_an_input_transcript_with_no_organism_is_a_miss(store: FactStore) -> None:
    _seed_orthologs(store)
    (g3,) = _add(store, ("G3", "G3.1"))
    _put_leaf(store, "wider", [g3])
    answer = evaluate(_orthologs(False, frozenset({_TOXO}), "wider"), store)
    assert answer == Missing(what="organism of transcript G3.1")


def test_a_gene_with_no_stored_rows_gives_an_empty_image(store: FactStore) -> None:
    at = _seed_orthologs(store)
    _put_leaf(store, "lone", [at["G2.1"]])
    answer = evaluate(_orthologs(False, frozenset({_NEOSPORA}), "lone"), store)
    assert answer == Answer(
        bits=FrozenBitMap(), counts=Counts(total=0, display=0), order=[]
    )


def test_an_image_combines_at_transcript_level(store: FactStore) -> None:
    at = _seed_orthologs(store)
    _put_leaf(store, "other", [at["H1.2"]])
    tree = CombineNode(
        op="INTERSECT",
        left=_orthologs(True, frozenset({_HAMMONDIA})),
        right=LeafNode(key="other"),
    )
    assert evaluate(tree, store) == Answer(
        bits=FrozenBitMap(), counts=Counts(total=0, display=0), order=[]
    )


def test_a_leaf_pages_in_its_stored_order(store: FactStore) -> None:
    _add(store, ("G1", "G1.1"), ("G2", "G2.1"), ("G3", "G3.1"))
    _put_leaf(store, "full", [2, 0, 1])
    answer = evaluate(LeafNode(key="full"), store)
    assert type(answer) is Answer
    order = answer.order
    assert isinstance(order, list)
    assert order == [2, 0, 1]
    assert page(order, 0, 2) == [2, 0]
    assert page(order, 1, 1) == [0]
    assert page(order, 2, 5) == [1]
    assert page(order, 3, 1) == []
    assert page(order, 0, 0) == []


def test_a_computed_node_pages_in_primary_key_order(store: FactStore) -> None:
    g2, g1b, g10, g1a = _add(
        store, ("G2", "G2.1"), ("G1", "G1.2"), ("G10", "G10.1"), ("G1", "G1.1")
    )
    _put_leaf(store, "left", [g2, g1b])
    _put_leaf(store, "right", [g10, g1a])
    answer = evaluate(_combine("UNION", "left", "right"), store)
    assert type(answer) is Answer
    order = answer.order
    assert isinstance(order, list)
    assert order == [g1a, g1b, g10, g2]
    assert page(order, 1, 2) == [g1b, g10]


def test_a_page_refuses_negative_bounds(store: FactStore) -> None:
    _add(store, ("G1", "G1.1"))
    _put_leaf(store, "full", [0])
    answer = evaluate(LeafNode(key="full"), store)
    assert type(answer) is Answer
    order = answer.order
    assert isinstance(order, list)
    with pytest.raises(ValidationError):
        page(order, -1, 1)
    with pytest.raises(ValidationError):
        page(order, 0, -1)


def test_a_tree_round_trips_through_json() -> None:
    tree = CombineNode(
        op="RMINUS",
        left=LeafNode(key="a"),
        right=OrthologNode(
            input=LeafNode(key="b"), organisms=frozenset({_TOXO}), syntenic=True
        ),
    )
    assert CombineNode.model_validate_json(tree.model_dump_json()) == tree


def _threshold(
    column: ThresholdColumn,
    low: str,
    high: str,
    organisms: frozenset[str] = frozenset({_TOXO}),
) -> ThresholdNode:
    return ThresholdNode(
        key=f"tm {low} {high}",
        search="GenesByTransmembraneDomains",
        organisms=organisms,
        column=column,
        low=Decimal(low),
        high=Decimal(high),
    )


def _index(store: FactStore, transcript: str) -> int:
    i = store.index.index_of(transcript)
    assert i is not None
    return i


def _universe(store: FactStore) -> dict[str, int]:
    rows = [
        ("G1", "G1.1", "0", "1", "3"),
        ("G1", "G1.2", "2", "2", "3"),
        ("G2", "G2.1", "5", "1", "1"),
        ("G3", "G3.1", None, None, None),
        ("G4", "G4.1", "6", "4", "4"),
    ]
    store.put_universe(
        [_TOXO],
        [
            UniverseRecord(
                id=RecordId(gene=gene, transcript=transcript, project="ToxoDB"),
                organism=_TOXO,
                attributes={
                    "tm_count": tm,
                    "exon_count": exons,
                    "gene_exon_count": gene_exons,
                },
            )
            for gene, transcript, tm, exons, gene_exons in rows
        ],
    )
    at = {transcript: _index(store, transcript) for _, transcript, *_ in rows}
    (at["H1.1"],) = _add(store, ("H1", "H1.1"))
    return at


def test_a_threshold_keeps_the_transcripts_inside_its_bounds(store: FactStore) -> None:
    at = _universe(store)
    answer = evaluate(_threshold("tm_count", "2", "5"), store)
    assert answer == Answer(
        bits=FrozenBitMap([at["G1.2"], at["G2.1"]]),
        counts=Counts(total=2, display=2),
        order=[at["G1.2"], at["G2.1"]],
    )


def test_a_threshold_pages_in_primary_key_order(store: FactStore) -> None:
    store.put_universe(
        [_TOXO],
        [
            UniverseRecord(
                id=RecordId(gene=gene, transcript=transcript, project="ToxoDB"),
                organism=_TOXO,
                attributes={"tm_count": "3"},
            )
            for gene, transcript in (("G2", "G2.1"), ("G10", "G10.1"), ("G1", "G1.1"))
        ],
    )
    answer = evaluate(_threshold("tm_count", "1", "5"), store)
    assert type(answer) is Answer
    assert answer.order == [
        _index(store, "G1.1"),
        _index(store, "G10.1"),
        _index(store, "G2.1"),
    ]


def test_a_null_value_never_matches(store: FactStore) -> None:
    at = _universe(store)
    answer = evaluate(_threshold("tm_count", "-1000", "1000"), store)
    assert _bits(answer) == FrozenBitMap(
        [at["G1.1"], at["G1.2"], at["G2.1"], at["G4.1"]]
    )


def test_scope_gene_marks_every_transcript_of_a_passing_gene(
    store: FactStore,
) -> None:
    at = _universe(store)
    by_gene = evaluate(_threshold("gene_exon_count", "3", "3"), store)
    assert _bits(by_gene) == FrozenBitMap([at["G1.1"], at["G1.2"]])
    by_transcript = evaluate(_threshold("exon_count", "2", "3"), store)
    assert _bits(by_transcript) == FrozenBitMap([at["G1.2"]])


def test_a_threshold_over_an_unread_universe_is_a_miss(store: FactStore) -> None:
    _universe(store)
    answer = evaluate(
        _threshold("tm_count", "0", "9", frozenset({_TOXO, _HAMMONDIA})), store
    )
    assert answer == Missing(what=f"record universe of {_HAMMONDIA}")


def test_a_threshold_over_an_unread_column_is_a_miss(store: FactStore) -> None:
    (e1,) = _placed(store, _EIMERIA, ("E1", "E1.1"))
    answer = evaluate(
        _threshold("gene_exon_count", "0", "9", frozenset({_EIMERIA})), store
    )
    assert answer == Missing(what=f"attribute gene_exon_count of {e1}")


def test_a_threshold_combines_with_a_leaf(store: FactStore) -> None:
    at = _universe(store)
    _put_leaf(store, "other", [at["G1.1"], at["G2.1"]])
    tree = CombineNode(
        op="INTERSECT",
        left=_threshold("tm_count", "1", "9"),
        right=LeafNode(key="other"),
    )
    assert _bits(evaluate(tree, store)) == FrozenBitMap([at["G2.1"]])


def test_a_cut_pair_read_is_a_miss_that_says_so(store: FactStore) -> None:
    _seed_orthologs(store)
    store.put_cut(OrthologRead(source=_TOXO, target=_EIMERIA, syntenic=True))
    answer = evaluate(_orthologs(True, frozenset({_EIMERIA})), store)
    assert answer == Missing(
        what=f"ortholog read cut: {_TOXO} -> {_EIMERIA} syntenic=yes"
    )


def test_a_threshold_names_only_a_column_the_read_checks() -> None:
    with pytest.raises(ValidationError):
        ThresholdNode.model_validate(
            {
                "key": "k",
                "search": "GenesByMolecularWeight",
                "organisms": [_TOXO],
                "column": "molecular_weight",
                "low": "0",
                "high": "1",
            }
        )


def _ids(*ids: str) -> IdListNode:
    return IdListNode(key="ids", ids=ids)


def _read_aliases(store: FactStore, *aliases: tuple[str, str]) -> None:
    store.put_site_organisms([_TOXO])
    store.put_alias_table(_TOXO, aliases)


def test_a_current_gene_id_gives_every_transcript_of_its_gene(
    store: FactStore,
) -> None:
    at = _universe(store)
    _read_aliases(store)

    answer = evaluate(_ids("g2", "G1"), store)

    assert answer == Answer(
        bits=FrozenBitMap([at["G2.1"], at["G1.1"], at["G1.2"]]),
        counts=Counts(total=3, display=2),
        order=[at["G2.1"], at["G1.1"], at["G1.2"]],
    )


def test_a_transcript_id_gives_that_transcript_only(store: FactStore) -> None:
    at = _universe(store)
    _read_aliases(store)

    answer = evaluate(_ids("G1.2", "g4.1"), store)

    assert answer == Answer(
        bits=FrozenBitMap([at["G1.2"], at["G4.1"]]),
        counts=Counts(total=2, display=2),
        order=[at["G1.2"], at["G4.1"]],
    )


def test_an_alias_gives_every_transcript_of_each_gene_it_names(
    store: FactStore,
) -> None:
    at = _universe(store)
    _read_aliases(store, ("OLD1", "G1"), ("SHARED", "G2"), ("SHARED", "G4"))

    one = evaluate(_ids("old1"), store)
    shared = evaluate(_ids("G4", "SHARED"), store)

    assert one == Answer(
        bits=FrozenBitMap([at["G1.1"], at["G1.2"]]),
        counts=Counts(total=2, display=1),
        order=[at["G1.1"], at["G1.2"]],
    )
    assert type(shared) is Answer
    assert shared.order == [at["G4.1"], at["G2.1"]]


def test_an_input_that_reaches_two_new_genes_has_no_order(store: FactStore) -> None:
    _universe(store)
    _read_aliases(store, ("SHARED", "G2"), ("SHARED", "G4"))

    answer = evaluate(_ids("SHARED"), store)

    assert type(answer) is Answer
    assert (answer.counts, answer.order) == (
        Counts(total=2, display=2),
        Missing(what="record order of an input that names two genes"),
    )


def test_an_id_list_is_missing_until_every_alias_table_is_read(
    store: FactStore,
) -> None:
    _universe(store)
    store.put_site_organisms([_TOXO, _NEOSPORA])
    store.put_alias_table(_TOXO, [])
    store.put_alias_table(_NEOSPORA, [])

    answer = evaluate(_ids("G2"), store)

    assert answer == Missing(
        what="the record universes and alias tables of the site are not all read"
    )


def test_an_id_in_neither_records_nor_aliases_is_missing(store: FactStore) -> None:
    _universe(store)
    _read_aliases(store)

    for unknown in ("NOPE", "G2 "):
        answer = evaluate(_ids("G2", unknown), store)

        assert answer == Missing(
            what=f"id {unknown} is neither a current id nor an alias"
        )


def test_a_gene_outside_a_read_universe_is_missing(store: FactStore) -> None:
    _universe(store)
    _read_aliases(store)

    answer = evaluate(_ids("H1"), store)

    assert answer == Missing(what="organism of gene H1")


def test_an_id_list_inside_a_combine_is_its_set(store: FactStore) -> None:
    at = _universe(store)
    _read_aliases(store)

    answer = evaluate(
        CombineNode(op="UNION", left=_ids("G2"), right=_ids("G4.1")), store
    )

    assert type(answer) is Answer
    assert answer.bits == FrozenBitMap([at["G2.1"], at["G4.1"]])


def test_transcripts_of_one_gene_that_fold_alike_have_no_order(
    store: FactStore,
) -> None:
    store.put_universe(
        [_TOXO],
        [
            UniverseRecord(
                id=RecordId(gene="G5", transcript=transcript, project="ToxoDB"),
                organism=_TOXO,
            )
            for transcript in ("G5.1", "G5-1")
        ],
    )
    _read_aliases(store)

    answer = evaluate(_ids("G5"), store)

    assert type(answer) is Answer
    assert answer.order == COLLATION_TIE
    assert answer.counts == Counts(total=2, display=1)


def test_a_union_over_ids_that_fold_alike_has_no_order(store: FactStore) -> None:
    g1, g2 = _add(store, ("cgd5_40", "cgd5_40-RA"), ("Cgd5_40", "Cgd5_40-RA"))
    _put_leaf(store, "left", [g1])
    _put_leaf(store, "right", [g2])

    answer = evaluate(_combine("UNION", "left", "right"), store)

    assert type(answer) is Answer
    assert answer.order == COLLATION_TIE


def _timed(store: FactStore, key: str, ms: float) -> None:
    store.put_leaf(
        key,
        Leaf(
            search="S",
            parameters={},
            status=200,
            counts=Counts(total=1, display=1),
            bits=None,
            order=None,
            ms=ms,
        ),
    )


def test_a_threshold_and_an_id_list_wait_for_their_own_leaf(store: FactStore) -> None:
    _timed(store, "tm 1 9", 9000.0)
    _timed(store, "ids", 300.0)
    _timed(store, "other", 20.0)

    assert latency_ms(_threshold("tm_count", "1", "9"), store) == 9000.0
    assert latency_ms(_ids("G1"), store) == 300.0
    tree = CombineNode(
        op="UNION", left=_ids("G1"), right=_threshold("tm_count", "1", "9")
    )
    assert latency_ms(tree, store) == 9000.0
