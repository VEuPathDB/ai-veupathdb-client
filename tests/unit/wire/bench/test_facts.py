import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError
from pyroaring import BitMap, FrozenBitMap

from veupathdb.testing.wire.bench.facts import FactStore, Leaf, Missing, Relation
from veupathdb.testing.wire.bench.records import Counts, RecordId


def _record(gene: str, transcript: str) -> RecordId:
    return RecordId(gene=gene, transcript=transcript, project="PlasmoDB")


def _to(gene: str, syntenic: bool) -> Relation:
    return Relation(target_gene=gene, organism="T", syntenic=syntenic)


THREE_TWO = Counts(total=3, display=2)


def _leaf(
    bits: FrozenBitMap | None,
    order: list[int] | None,
    counts: Counts = THREE_TWO,
) -> Leaf:
    return Leaf(
        search="GenesByTaxon",
        parameters={"organism": '["Plasmodium falciparum 3D7"]'},
        status=200,
        counts=counts,
        bits=bits,
        order=order,
        ms=412.5,
    )


def _indexed(store: FactStore) -> None:
    for gene, transcript in (("G1", "G1.1"), ("G1", "G1.2"), ("G2", "G2.1")):
        store.index.add(_record(gene, transcript))


def test_a_leaf_round_trips_through_the_file(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    leaf = _leaf(FrozenBitMap([0, 1, 2]), [2, 0, 1])
    with FactStore.open(path) as store:
        for gene, transcript in (("G1", "G1.1"), ("G1", "G1.2"), ("G2", "G2.1")):
            store.index.add(_record(gene, transcript))
        store.put_leaf("leaf-1", leaf)
        store.put_attribute(0, "organism", "Plasmodium falciparum 3D7")
        store.put_attribute(1, "product", None)
        store.put_relations(
            "G1", [Relation(target_gene="H1", organism="T", syntenic=True)]
        )
        store.put_universe("Plasmodium falciparum 3D7")
        store.put_keyed("exchange-1", "ab" * 32)
        store.put_alias("PF3D7_OLD", "G1")
    with FactStore.open(path) as reopened:
        stored = reopened.leaf("leaf-1")
        assert stored == leaf
        assert stored is not None
        assert stored.bits == BitMap([0, 1, 2])
        assert reopened.index.index_of("G2.1") == 2
        assert reopened.index.counts(BitMap([0, 1, 2])) == Counts(total=3, display=2)
        assert reopened.attribute(0, "organism") == "Plasmodium falciparum 3D7"
        assert reopened.attribute(1, "product") is None
        assert reopened.attribute(2, "organism") == Missing(
            what="attribute organism of 2"
        )
        assert reopened.relation("G1") == [
            Relation(target_gene="H1", organism="T", syntenic=True)
        ]
        assert reopened.universe_read("Plasmodium falciparum 3D7")
        assert not reopened.universe_read("Toxoplasma gondii ME49")
        assert reopened.index.transcripts_of("G1") == [0, 1]
        assert reopened.index.transcripts_of("G9") == []
        assert reopened.keyed("exchange-1") == "ab" * 32
        assert reopened.keyed("exchange-2") is None
        assert reopened.alias("PF3D7_OLD") == "G1"
        assert reopened.alias("PF3D7_NONE") is None
        assert reopened.leaf("leaf-2") is None


def test_a_count_only_leaf_keeps_no_bits(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with FactStore.open(path) as store:
        store.put_leaf("leaf-1", _leaf(None, None))
    with FactStore.open(path) as reopened:
        stored = reopened.leaf("leaf-1")
        assert stored is not None
        assert stored.bits is None
        assert stored.order is None
        assert stored.counts == Counts(total=3, display=2)


def test_an_empty_leaf_keeps_an_empty_bitmap(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with FactStore.open(path) as store:
        store.put_leaf("leaf-1", _leaf(FrozenBitMap(), [], Counts(total=0, display=0)))
    with FactStore.open(path) as reopened:
        stored = reopened.leaf("leaf-1")
        assert stored is not None
        assert stored.bits == BitMap()
        assert stored.order == []


def test_an_unread_gene_has_no_relation(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.index.add(_record("G1", "G1.1"))
        assert store.relation("G1") is None


def test_a_gene_read_with_no_orthologs_has_an_empty_relation(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with FactStore.open(path) as store:
        store.put_relations("G1", [])
    with FactStore.open(path) as reopened:
        assert reopened.relation("G1") == []


class _FillStoppedError(Exception):
    pass


def test_a_relation_written_again_replaces_the_first(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_relations("G1", [_to("H1", False)])
        store.put_relations("G1", [_to("H2", True), _to("H3", False)])
        assert store.relation("G1") == [_to("H2", True), _to("H3", False)]


def _fill_one_relation_then_stop(path: Path) -> None:
    with FactStore.open(path) as store:
        store.put_relations("G1", [_to("H1", False)])
        store.put_universe("T")
        raise _FillStoppedError


def _fill_commit_then_stop(path: Path) -> None:
    with FactStore.open(path) as store:
        store.index.add(_record("G1", "G1.1"))
        store.put_relations("G1", [_to("H1", True)])
        store.put_alias("PF3D7_OLD", "G1")
        store.commit()
        store.put_relations("H1", [_to("G1", True)])
        store.put_alias("PF3D7_LATE", "G1")
        raise _FillStoppedError


def test_a_failed_fill_stores_no_relation(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with pytest.raises(_FillStoppedError):
        _fill_one_relation_then_stop(path)
    with FactStore.open(path) as reopened:
        assert reopened.relation("G1") is None
        assert not reopened.universe_read("T")


def test_committed_facts_outlive_a_failed_fill(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with pytest.raises(_FillStoppedError):
        _fill_commit_then_stop(path)
    with FactStore.open(path) as reopened:
        assert reopened.index.index_of("G1.1") == 0
        assert reopened.relation("G1") == [_to("H1", True)]
        assert reopened.alias("PF3D7_OLD") == "G1"
        assert reopened.relation("H1") is None
        assert reopened.alias("PF3D7_LATE") is None


def test_a_relation_write_that_fails_midway_stores_none(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_relations("G1", [_to("H1", False)])
        store.commit()
        with pytest.raises(sqlite3.IntegrityError):
            store.put_relations("G2", [_to("H1", False), _to("H1", True)])
        store.commit()
        assert store.relation("G2") is None
        assert store.relation("G1") == [_to("H1", False)]


def test_a_relation_target_gene_cannot_be_empty() -> None:
    with pytest.raises(ValidationError):
        Relation(target_gene="", organism="T", syntenic=False)


ALL = FrozenBitMap([0, 1, 2])


@pytest.mark.parametrize(
    "leaf",
    [
        _leaf(ALL, None, Counts(total=3, display=3)),
        _leaf(ALL, None, Counts(total=2, display=2)),
        _leaf(ALL, [0, 1]),
        _leaf(ALL, [0, 1, 1, 2]),
        _leaf(ALL, [0, 1, 1]),
        _leaf(None, [0, 1, 2]),
    ],
)
def test_a_leaf_whose_counts_or_order_disagree_with_its_bits_is_refused(
    tmp_path: Path, leaf: Leaf
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        _indexed(store)
        with pytest.raises(ValueError, match="leaf-1"):
            store.put_leaf("leaf-1", leaf)
        assert store.leaf("leaf-1") is None


@pytest.mark.parametrize(
    ("first", "second", "kept"),
    [
        (_leaf(ALL, [2, 0, 1]), _leaf(None, None), _leaf(ALL, [2, 0, 1])),
        (_leaf(None, None), _leaf(ALL, None), _leaf(ALL, None)),
        (_leaf(ALL, None), _leaf(ALL, [1, 2, 0]), _leaf(ALL, [1, 2, 0])),
        (_leaf(ALL, [1, 2, 0]), _leaf(ALL, None), _leaf(ALL, [1, 2, 0])),
    ],
)
def test_the_fuller_of_two_agreeing_reads_is_kept(
    tmp_path: Path, first: Leaf, second: Leaf, kept: Leaf
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        _indexed(store)
        store.put_leaf("leaf-1", first)
        store.put_leaf("leaf-1", second)
        assert store.leaf("leaf-1") == kept


@pytest.mark.parametrize(
    ("second", "rival"),
    [
        (_leaf(None, None, Counts(total=4, display=2)), "counts"),
        (_leaf(FrozenBitMap([0, 2]), None, Counts(total=2, display=2)), "counts"),
        (_leaf(ALL, [0, 1, 2]), "order"),
    ],
)
def test_a_read_that_rivals_the_held_leaf_is_refused(
    tmp_path: Path, second: Leaf, rival: str
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        _indexed(store)
        store.index.add(_record("G3", "G3.1"))
        store.put_leaf("leaf-1", _leaf(ALL, [2, 0, 1]))
        with pytest.raises(ValueError, match=rival):
            store.put_leaf("leaf-1", second)
        assert store.leaf("leaf-1") == _leaf(ALL, [2, 0, 1])


def test_two_whole_reads_with_other_records_are_refused(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        _indexed(store)
        store.index.add(_record("G3", "G3.1"))
        store.put_leaf("leaf-1", _leaf(ALL, None))
        with pytest.raises(ValueError, match="records"):
            store.put_leaf("leaf-1", _leaf(FrozenBitMap([0, 1, 3]), None))
