"""A parameter's shown name drops the trailing colon a site prints after it."""

from __future__ import annotations

import pytest

from veupathdb.wdk import WDKStringParam


@pytest.mark.parametrize(
    ("display_name", "shown"),
    [
        ("Protein Coding Only:", "Protein Coding Only"),
        ("Channel :", "Channel"),
        (
            "To calculate fold-changes, use a floor of: ",
            "To calculate fold-changes, use a floor of",
        ),
        ("Organism", "Organism"),
        ("Ratio (A:B)", "Ratio (A:B)"),
    ],
)
def test_the_shown_name_drops_a_trailing_colon(display_name: str, shown: str) -> None:
    param = WDKStringParam(name="proteinCodingOnly", display_name=display_name)
    assert param.shown_name == shown


@pytest.mark.parametrize("display_name", [":", " : ", ""])
def test_a_name_with_nothing_left_shows_the_parameter_name(display_name: str) -> None:
    param = WDKStringParam(name="proteinCodingOnly", display_name=display_name)
    assert param.shown_name == "proteinCodingOnly"


def test_the_wire_display_name_is_kept() -> None:
    param = WDKStringParam(name="channel", display_name="Channel :")
    assert param.display_name == "Channel :"
