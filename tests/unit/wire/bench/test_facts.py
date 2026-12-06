from pathlib import Path

from pyroaring import BitMap

from veupathdb.testing.wire.bench.facts import FactStore, Leaf, Missing, Relation
from veupathdb.testing.wire.bench.records import Counts, RecordId


def _record(gene: str, transcript: str) -> RecordId:
    return RecordId(gene=gene, transcript=transcript, project="PlasmoDB")


def _leaf(bits: BitMap | None, order: list[int] | None) -> Leaf:
    return Leaf(
        search="GenesByTaxon",
        parameters={"organism": '["Plasmodium falciparum 3D7"]'},
        status=200,
        counts=Counts(total=3, display=2),
        bits=bits,
        order=order,
        ms=412.5,
    )


def test_a_leaf_round_trips_through_the_file(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    leaf = _leaf(BitMap([0, 1, 2]), [2, 0, 1])
    with FactStore.open(path) as store:
        for gene, transcript in (("G1", "G1.1"), ("G1", "G1.2"), ("G2", "G2.1")):
            store.index.add(_record(gene, transcript))
        store.put_leaf("leaf-1", leaf)
        store.put_attribute(0, "organism", "Plasmodium falciparum 3D7")
        store.put_attribute(1, "product", None)
        store.put_relation(0, 2, syntenic=True)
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
        assert reopened.relation(0) == [Relation(target=2, syntenic=True)]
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
        store.put_leaf("leaf-1", _leaf(BitMap(), []))
    with FactStore.open(path) as reopened:
        stored = reopened.leaf("leaf-1")
        assert stored is not None
        assert stored.bits == BitMap()
        assert stored.order == []


def test_an_unread_gene_has_no_relation(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        source = store.index.add(_record("G1", "G1.1"))
        assert store.relation(source) is None


def test_a_gene_read_with_no_orthologs_has_an_empty_relation(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with FactStore.open(path) as store:
        source = store.index.add(_record("G1", "G1.1"))
        store.put_relation_read(source)
    with FactStore.open(path) as reopened:
        assert reopened.relation(source) == []


def test_a_relation_read_twice_keeps_one_row_per_target(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_relation_read(0)
        store.put_relation(0, 1, syntenic=False)
        store.put_relation(0, 1, syntenic=False)
        store.put_relation_read(0)
        assert store.relation(0) == [Relation(target=1, syntenic=False)]
