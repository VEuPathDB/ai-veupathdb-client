import pytest
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.collation import collated
from veupathdb.testing.wire.bench.records import RecordId, RecordIndex

RECORDED_PAIRS = [
    ("cgd5_3960", "Cgd5_40"),
    ("cgd7_2200", "Cgd7_2213"),
    ("Tb11.0110", "Tb11.01.6240"),
    ("Tb927.10.4780", "Tb927.1.05"),
]


@pytest.mark.parametrize(("first", "second"), RECORDED_PAIRS)
def test_a_recorded_site_order_is_the_collation_order(first: str, second: str) -> None:
    assert collated([(second,), (first,)]) == [1, 0]
    assert collated([(first,), (second,)]) == [0, 1]


@pytest.mark.parametrize(("first", "second"), RECORDED_PAIRS)
def test_a_recorded_pair_pages_in_site_order(first: str, second: str) -> None:
    index = RecordIndex(
        [
            RecordId(gene=second, transcript=f"{second}-RA", project="P"),
            RecordId(gene=first, transcript=f"{first}-RA", project="P"),
        ]
    )

    assert index.primary_key_order(FrozenBitMap([0, 1])) == [1, 0]


def test_two_ids_that_fold_alike_have_no_order() -> None:
    assert collated([("G_1",), ("g1",)]) is None
    assert collated([("Tb.1",), ("Tb1",)]) is None


def test_a_fold_tie_in_a_later_column_has_no_order() -> None:
    assert collated([("G1", "G1.1"), ("G1", "G1-1")]) is None


def test_a_fold_tie_under_another_deciding_column_has_an_order() -> None:
    assert collated([("G2", "x.1"), ("G1", "x-1")]) == [1, 0]


def test_one_id_twice_has_an_order() -> None:
    assert collated([("G1", "G1.1"), ("G1", "G1.2")]) == [0, 1]


def test_an_index_with_a_fold_tie_has_no_primary_key_order() -> None:
    index = RecordIndex(
        [
            RecordId(gene="G_1", transcript="G_1.1", project="P"),
            RecordId(gene="g1", transcript="g1.1", project="P"),
        ]
    )

    assert index.primary_key_order(FrozenBitMap([0, 1])) is None
