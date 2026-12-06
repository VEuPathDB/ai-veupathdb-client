import pytest
from pydantic import ValidationError

from veupathdb.testing.wire.bench.wdk_bodies import StepCreate


def test_a_step_create_holds_its_custom_name() -> None:
    sent = StepCreate.model_validate_json(
        '{"searchName": "S", "searchConfig": {"parameters": {}}, "customName": "n"}'
    )

    assert (sent.search_name, sent.custom_name) == ("S", "n")


def test_a_step_create_with_a_key_wdk_bodies_do_not_know_is_refused() -> None:
    with pytest.raises(ValidationError, match="expanded"):
        StepCreate.model_validate_json(
            '{"searchName": "S", "searchConfig": {"parameters": {}}, "expanded": 1}'
        )
