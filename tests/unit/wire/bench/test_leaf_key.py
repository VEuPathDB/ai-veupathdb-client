from veupathdb.json_types import JSONValue
from veupathdb.testing.wire.bench.leaf_key import leaf_key


def test_parameter_name_order_does_not_change_the_key() -> None:
    first = leaf_key("transcript", "GenesByTaxon", {"a": "1", "b": "2"})
    second = leaf_key("transcript", "GenesByTaxon", {"b": "2", "a": "1"})
    assert first == second


def test_multi_pick_value_order_changes_the_key() -> None:
    first = leaf_key("transcript", "GenesByTaxon", {"organism": '["a","b"]'})
    second = leaf_key("transcript", "GenesByTaxon", {"organism": '["b","a"]'})
    assert first != second


def test_record_type_is_part_of_the_key() -> None:
    first = leaf_key("transcript", "GenesByTaxon", {"a": "1"})
    second = leaf_key("gene", "GenesByTaxon", {"a": "1"})
    assert first != second


def test_a_weight_changes_the_key() -> None:
    first = leaf_key("transcript", "GenesByTaxon", {"a": "1"})
    second = leaf_key("transcript", "GenesByTaxon", {"a": "1"}, weight=10)
    assert first != second


def test_filters_change_the_key_and_their_order_matters() -> None:
    first: JSONValue = {"name": "matched_transcript_filter_array", "value": "Y"}
    second: JSONValue = {"name": "gene_boolean_filter_array", "value": "N"}
    bare = leaf_key("transcript", "GenesByTaxon", {"a": "1"})
    one = leaf_key("transcript", "GenesByTaxon", {"a": "1"}, [first, second])
    other = leaf_key("transcript", "GenesByTaxon", {"a": "1"}, [second, first])
    assert len({bare, one, other}) == 3
