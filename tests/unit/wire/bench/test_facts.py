import sqlite3
from pathlib import Path

import pytest
from pydantic import ValidationError
from pyroaring import BitMap, FrozenBitMap

from veupathdb.testing.wire.bench.facts import (
    FactStore,
    Leaf,
    Missing,
    OrthologRead,
    Relation,
    UniverseRecord,
)
from veupathdb.testing.wire.bench.records import Counts, RecordId


def _record(gene: str, transcript: str) -> RecordId:
    return RecordId(gene=gene, transcript=transcript, project="PlasmoDB")


PF = "Plasmodium falciparum 3D7"
PV = "Plasmodium vivax P01"
PF_PV = OrthologRead(source=PF, target=PV, syntenic=False)


def _in(
    organism: str, gene: str, transcript: str, **attributes: str | None
) -> UniverseRecord:
    return UniverseRecord(
        id=_record(gene, transcript), organism=organism, attributes=attributes
    )


def _to(gene: str, target: int) -> Relation:
    return Relation(gene=gene, target=target)


def _targets(store: FactStore, count: int) -> None:
    for n in range(count):
        store.index.add(_record(f"V{n}", f"V{n}.1"))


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
        store.put_universe([PF], [_in(PF, "G1", "G1.1", note="x", product=None)])
        store.put_relations(PF_PV, [_to("G1", 2)])
        store.put_alias_table(PF, [("PF3D7_OLD", "G1")])
    with FactStore.open(path) as reopened:
        stored = reopened.leaf("leaf-1")
        assert stored == leaf
        assert stored is not None
        assert stored.bits == BitMap([0, 1, 2])
        assert reopened.index.index_of("G2.1") == 2
        assert reopened.index.counts(BitMap([0, 1, 2])) == Counts(total=3, display=2)
        assert reopened.attribute(0, "note") == "x"
        assert reopened.attribute(0, "product") is None
        assert reopened.attribute(2, "note") == Missing(what="attribute note of 2")
        assert reopened.organism(0) == PF
        assert reopened.organism(1) is None
        assert reopened.organism(2) == PV
        assert reopened.relation(PF_PV, "G1") == [2]
        assert reopened.relation(PF_PV, "G2") == []
        assert (
            reopened.relation(PF_PV.model_copy(update={"syntenic": True}), "G1") is None
        )
        assert reopened.universe_read("Plasmodium falciparum 3D7")
        assert not reopened.universe_read("Toxoplasma gondii ME49")
        assert reopened.alias_genes("PF3D7_OLD") == ["G1"]
        assert reopened.alias_genes("PF3D7_NONE") == []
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


def test_an_unread_pair_has_no_relation(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        _targets(store, 1)
        store.put_relations(PF_PV, [_to("G1", 0)])
        assert store.relation(PF_PV.model_copy(update={"target": PF}), "G1") is None
        assert store.relation(PF_PV.model_copy(update={"source": PV}), "G1") is None


def test_a_pair_read_with_no_orthologs_has_empty_relations(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with FactStore.open(path) as store:
        store.put_relations(PF_PV, [])
    with FactStore.open(path) as reopened:
        assert reopened.relation(PF_PV, "G1") == []


class _FillStoppedError(Exception):
    pass


def test_a_pair_read_again_must_give_the_same_rows(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        _targets(store, 3)
        store.put_relations(PF_PV, [_to("G1", 2), _to("G1", 1), _to("G2", 0)])
        store.put_relations(PF_PV, [_to("G2", 0), _to("G1", 1), _to("G1", 2)])
        with pytest.raises(ValueError, match=f"ortholog read {PF} -> {PV} syntenic=no"):
            store.put_relations(PF_PV, [_to("G1", 2), _to("G1", 1)])
        assert store.relation(PF_PV, "G1") == [1, 2]
        assert store.relation(PF_PV, "G2") == [0]


def test_a_relation_to_a_transcript_of_another_organism_is_refused(
    tmp_path: Path,
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_universe([PF], [_in(PF, "G1", "G1.1")])
        store.index.add(_record("V0", "V0.1"))
        with pytest.raises(ValueError, match=rf"G1\.1 is in {PF}, not {PV}"):
            store.put_relations(PF_PV, [_to("G1", 1), _to("G1", 0)])
        assert store.relation(PF_PV, "G1") is None
        assert store.organism(1) is None


def test_a_pair_read_places_its_targets_in_the_target_organism(
    tmp_path: Path,
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        _targets(store, 2)
        store.put_relations(PF_PV, [_to("G1", 0), _to("G2", 1)])
        assert [store.organism(0), store.organism(1)] == [PV, PV]


def test_a_pair_read_outside_a_read_universe_is_refused(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_universe([PV], [_in(PV, "V0", "V0.1")])
        store.index.add(_record("V3", "V3.1"))
        with pytest.raises(
            ValueError,
            match=rf"universe of {PV} and ortholog read {PF} -> {PV} syntenic=no.*V3\.1",
        ):
            store.put_relations(PF_PV, [_to("G1", 0), _to("G1", 1)])
        assert store.relation(PF_PV, "G1") is None
        assert store.organism(1) is None
        store.put_relations(PF_PV, [_to("G1", 0)])
        assert store.relation(PF_PV, "G1") == [0]


def test_a_record_keeps_one_organism(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_universe([PF], [_in(PF, "G1", "G1.1")])
        store.put_universe([PF], [_in(PF, "G1", "G1.1")])
        with pytest.raises(ValueError, match=rf"G1\.1 is in {PF}, not {PV}"):
            store.put_universe([PV], [_in(PV, "G1", "G1.1")])
        assert store.organism(0) == PF
        assert not store.universe_read(PV)


def _fill_one_relation_then_stop(path: Path) -> None:
    with FactStore.open(path) as store:
        _targets(store, 1)
        store.put_relations(PF_PV, [_to("G1", 0)])
        store.put_universe(["T"], [])
        raise _FillStoppedError


def _fill_commit_then_stop(path: Path) -> None:
    late = OrthologRead(source=PV, target=PV, syntenic=True)
    with FactStore.open(path) as store:
        _targets(store, 1)
        store.put_relations(PF_PV, [_to("G1", 0)])
        store.put_alias_table(PF, [("PF3D7_OLD", "G1")])
        store.commit()
        store.put_relations(late, [_to("V0", 0)])
        store.put_alias_table(PV, [("PF3D7_LATE", "G1")])
        raise _FillStoppedError


def test_a_failed_fill_stores_no_relation(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with pytest.raises(_FillStoppedError):
        _fill_one_relation_then_stop(path)
    with FactStore.open(path) as reopened:
        assert reopened.relation(PF_PV, "G1") is None
        assert reopened.index.index_of("V0.1") is None
        assert not reopened.universe_read("T")


def test_committed_facts_outlive_a_failed_fill(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with pytest.raises(_FillStoppedError):
        _fill_commit_then_stop(path)
    with FactStore.open(path) as reopened:
        assert reopened.index.index_of("V0.1") == 0
        assert reopened.organism(0) == PV
        assert reopened.relation(PF_PV, "G1") == [0]
        assert reopened.alias_genes("PF3D7_OLD") == ["G1"]
        late = OrthologRead(source=PV, target=PV, syntenic=True)
        assert reopened.relation(late, "V0") is None
        assert reopened.alias_genes("PF3D7_LATE") == []


def test_a_relation_write_that_fails_midway_stores_none(tmp_path: Path) -> None:
    other = PF_PV.model_copy(update={"syntenic": True})
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        _targets(store, 1)
        store.put_relations(PF_PV, [_to("G1", 0)])
        store.commit()
        with pytest.raises(sqlite3.IntegrityError):
            store.put_relations(other, [_to("G2", 0), _to("G2", 0)])
        store.commit()
        assert store.relation(other, "G2") is None
        assert store.relation(PF_PV, "G1") == [0]


@pytest.mark.parametrize(
    "fields", [{"gene": "", "target": 0}, {"gene": "G1", "target": -1}]
)
def test_a_relation_needs_a_gene_and_a_record_index(fields: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Relation.model_validate(fields)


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


def test_an_organism_lists_its_transcripts_once_its_universe_is_read(
    tmp_path: Path,
) -> None:
    path = tmp_path / "facts.sqlite"
    with FactStore.open(path) as store:
        _indexed(store)
        assert store.transcripts_in(PF) == Missing(what=f"record universe of {PF}")
        store.put_universe([PF], [_in(PF, "G1", "G1.1"), _in(PF, "G2", "G2.1")])
    with FactStore.open(path) as reopened:
        assert reopened.transcripts_in(PF) == FrozenBitMap([0, 2])
        assert reopened.transcripts_in(PV) == Missing(what=f"record universe of {PV}")


PF_UNIVERSE = [
    _in(PF, "G1", "G1.1", tm_count="2", exon_count="3"),
    _in(PF, "G1", "G1.2", tm_count=None, exon_count="1"),
    _in(PF, "G2", "G2.1", tm_count="0", exon_count=None),
]


def test_a_universe_read_places_its_records_and_columns(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with FactStore.open(path) as store:
        store.put_universe([PF, PV], PF_UNIVERSE)
    with FactStore.open(path) as reopened:
        assert reopened.transcripts_in(PF) == FrozenBitMap([0, 1, 2])
        assert reopened.transcripts_in(PV) == FrozenBitMap()
        assert reopened.attribute(0, "tm_count") == "2"
        assert reopened.attribute(1, "tm_count") is None
        assert reopened.attribute(2, "exon_count") is None


def test_a_universe_read_again_with_the_same_facts_is_kept(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_universe([PF], PF_UNIVERSE)
        store.put_universe([PF], list(reversed(PF_UNIVERSE)))
        assert store.transcripts_in(PF) == FrozenBitMap([0, 1, 2])


@pytest.mark.parametrize(
    ("second", "rival"),
    [
        (PF_UNIVERSE[:2], "transcripts"),
        ([*PF_UNIVERSE, _in(PF, "G3", "G3.1")], "transcripts"),
        (
            [*PF_UNIVERSE[:2], _in(PF, "G2", "G2.1", tm_count="1", exon_count=None)],
            r"tm_count of G2\.1",
        ),
        (
            [*PF_UNIVERSE[:2], _in(PF, "G2", "G2.1", tm_count="0", exon_count="2")],
            r"exon_count of G2\.1",
        ),
    ],
)
def test_a_universe_read_again_with_other_facts_is_refused(
    tmp_path: Path, second: list[UniverseRecord], rival: str
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_universe([PF], PF_UNIVERSE)
        with pytest.raises(
            ValueError, match=f"universe of {PF} has two reads.*{rival}"
        ):
            store.put_universe([PF], second)
        assert store.attribute(2, "tm_count") == "0"
        assert store.index.index_of("G3.1") is None


def test_a_universe_that_lacks_a_held_transcript_is_refused(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        i = store.index.add(_record("G9", "G9.1"))
        store.put_relations(
            OrthologRead(source=PV, target=PF, syntenic=False), [_to("V1", i)]
        )
        with pytest.raises(ValueError, match=r"universe of .* lacks .*G9\.1"):
            store.put_universe([PF], PF_UNIVERSE)
        assert not store.universe_read(PF)


def test_a_universe_record_of_an_organism_not_asked_for_is_refused(
    tmp_path: Path,
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        with pytest.raises(ValueError, match=PV):
            store.put_universe([PF], [*PF_UNIVERSE, _in(PV, "V1", "V1.1")])
        assert not store.universe_read(PF)
        assert store.index.index_of("G1.1") is None


def test_a_cut_pair_read_is_marked_and_stays_unread(tmp_path: Path) -> None:
    path = tmp_path / "facts.sqlite"
    with FactStore.open(path) as store:
        store.put_cut(PF_PV)
    with FactStore.open(path) as reopened:
        assert reopened.cut(PF_PV)
        assert not reopened.cut(PF_PV.model_copy(update={"syntenic": True}))
        assert reopened.relation(PF_PV, "G1") is None


def _written(path: Path, keys: list[str], aliases: list[tuple[str, str]]) -> str:
    with FactStore.open(path) as store:
        store.index.add(_record("G1", "G1.1"))
        store.index.add(_record("G1", "G1.2"))
        store.index.add(_record("G2", "G2.1"))
        for key in keys:
            store.put_leaf(key, _leaf(FrozenBitMap([0, 1, 2]), [2, 0, 1]))
        store.put_alias_table(PF, aliases)
        return store.digest()


def test_the_digest_does_not_depend_on_the_order_of_writes(tmp_path: Path) -> None:
    one = _written(tmp_path / "one.sqlite", ["x", "y", "z"], [("b", "G2"), ("a", "G1")])
    two = _written(tmp_path / "two.sqlite", ["z", "x", "y"], [("a", "G1"), ("b", "G2")])

    assert one == two
    with (
        sqlite3.connect(tmp_path / "one.sqlite") as first,
        sqlite3.connect(tmp_path / "two.sqlite") as second,
    ):
        assert list(first.iterdump()) != list(second.iterdump())


def test_an_alias_is_matched_without_case_and_may_name_two_genes(
    tmp_path: Path,
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_alias_table(PF, [("Shared", "G2"), ("SHARED", "G1")])
        store.put_alias_table(PV, [("shared", "G1")])

        assert store.alias_genes("sHaReD") == ["G1", "G2"]
        assert store.alias_genes("share") == []


def test_the_site_ids_are_read_once_each_organism_has_its_universe_and_aliases(
    tmp_path: Path,
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        before = store.site_ids_read()
        store.put_site_organisms([PF, PV])
        store.put_alias_table(PF, [])
        store.put_alias_table(PV, [])
        aliases_only = store.site_ids_read()
        store.put_universe([PF], [])
        partly = store.site_ids_read()
        store.put_universe([PV], [])

        assert (before, aliases_only, partly, store.site_ids_read()) == (
            False,
            False,
            False,
            True,
        )
        assert store.alias_read(PF)


def test_a_second_alias_read_of_an_organism_must_agree(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_alias_table(PF, [("OLD1", "G1"), ("OLD2", "G1")])
        store.put_alias_table(PF, [("OLD2", "G1"), ("OLD1", "G1")])
        for other in (
            [("OLD1", "G1")],
            [("OLD1", "G1"), ("OLD2", "G1"), ("OLD1", "G2")],
        ):
            with pytest.raises(ValueError, match=f"alias table of {PF}"):
                store.put_alias_table(PF, other)

        assert store.alias_genes("OLD1") == ["G1"]


def test_two_site_organism_lists_that_disagree_are_refused(tmp_path: Path) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        store.put_site_organisms([PF, PV])
        store.put_site_organisms([PV, PF])
        with pytest.raises(ValueError, match="site organisms"):
            store.put_site_organisms([PF])


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (_leaf(None, None), _leaf(FrozenBitMap([0, 1, 2]), [2, 0, 1])),
        (_leaf(FrozenBitMap([0, 1, 2]), [2, 0, 1]), _leaf(None, None)),
    ],
)
@pytest.mark.parametrize(("slow", "fast"), [(12000.0, 2000.0), (2000.0, 12000.0)])
def test_a_leaf_read_twice_keeps_the_longer_time(
    tmp_path: Path, first: Leaf, second: Leaf, slow: float, fast: float
) -> None:
    with FactStore.open(tmp_path / "facts.sqlite") as store:
        for gene, transcript in (("G1", "G1.1"), ("G1", "G1.2"), ("G2", "G2.1")):
            store.index.add(_record(gene, transcript))
        store.put_leaf("k", first.model_copy(update={"ms": slow}))
        store.put_leaf("k", second.model_copy(update={"ms": fast}))

        leaf = store.leaf("k")
    assert leaf is not None
    assert leaf.ms == 12000.0
    assert leaf.bits == FrozenBitMap([0, 1, 2])
