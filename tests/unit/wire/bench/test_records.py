import pytest
from pyroaring import BitMap, FrozenBitMap

from veupathdb.testing.wire.bench.records import Counts, RecordId, RecordIndex


def _record(gene: str, transcript: str) -> RecordId:
    return RecordId(gene=gene, transcript=transcript, project="PlasmoDB")


def test_a_two_transcript_gene_counts_once_in_genes() -> None:
    index = RecordIndex()
    first = index.add(_record("G1", "G1.1"))
    second = index.add(_record("G1", "G1.2"))
    bits = BitMap([first, second])
    assert index.counts(bits) == Counts(total=2, display=1)
    assert index.genes(bits) == frozenset({"G1"})
    assert index.counts(FrozenBitMap(bits)) == Counts(total=2, display=1)


def test_add_is_idempotent() -> None:
    index = RecordIndex()
    first = index.add(_record("G1", "G1.1"))
    other = index.add(_record("G2", "G2.1"))
    again = index.add(_record("G1", "G1.1"))
    assert (first, other, again) == (0, 1, 0)
    assert index.index_of("G1.1") == 0
    assert index.index_of("G3.1") is None
    assert index.record(1) == _record("G2", "G2.1")


def test_a_transcript_under_another_gene_is_refused() -> None:
    index = RecordIndex()
    index.add(_record("G1", "G1.1"))
    with pytest.raises(ValueError, match=r"G1\.1"):
        index.add(_record("G2", "G1.1"))
