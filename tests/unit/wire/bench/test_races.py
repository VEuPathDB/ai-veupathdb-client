from pathlib import Path

import pytest
from tests.unit.wire.bench._wire import USER, Recorder

from veupathdb.json_types import JSONValue
from veupathdb.testing.wire import Exchange, WireStore
from veupathdb.testing.wire.bench.answer.judged import strategy_of
from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.bench.races import deleted_in_flight

STRATEGIES = f"{USER}/strategies"


def _exchanges(
    tmp_path: Path,
    *,
    deleted: int | None = 214698001,
    status: int = 204,
    between: bool = False,
    later: list[int] | None = None,
) -> tuple[WireStore, list[Exchange], int]:
    store = WireStore(tmp_path / "wire")
    wire = Recorder(store)
    wire.add("POST", STRATEGIES, {"name": "b"}, {"id": 214698001})
    if deleted is not None:
        wire.add("DELETE", f"{STRATEGIES}/{deleted}", status=status)
    if between:
        wire.add("GET", f"{STRATEGIES}/214698000", response={"strategyId": 214698000})
    read = wire.add(
        "GET",
        STRATEGIES,
        response=[{"strategyId": 214698001}, {"strategyId": 214698000}],
    )
    if later is not None:
        wire.add("GET", STRATEGIES, response=[{"strategyId": one} for one in later])
    return store, wire.exchanges, read.seq


def _deleted(store: WireStore, exchanges: list[Exchange], seq: int) -> str | None:
    def body(exchange: Exchange) -> bytes:
        return b"" if exchange.response is None else store.read_body(exchange.response)

    return deleted_in_flight(exchanges, seq, body)


@pytest.mark.parametrize("later", [None, [214698000]])
def test_a_read_right_after_a_delete_names_the_deleted_strategy(
    tmp_path: Path, later: list[int] | None
) -> None:
    assert _deleted(*_exchanges(tmp_path, later=later)) == "214698001"


def test_a_read_after_no_delete_names_nothing(tmp_path: Path) -> None:
    assert _deleted(*_exchanges(tmp_path, deleted=None)) is None


def test_a_refused_delete_names_nothing(tmp_path: Path) -> None:
    assert _deleted(*_exchanges(tmp_path, status=404)) is None


def test_a_read_not_right_after_the_delete_names_nothing(tmp_path: Path) -> None:
    assert _deleted(*_exchanges(tmp_path, between=True)) is None


def test_a_later_read_that_still_shows_the_strategy_names_nothing(
    tmp_path: Path,
) -> None:
    assert _deleted(*_exchanges(tmp_path, later=[214698001, 214698000])) is None


@pytest.mark.parametrize(
    ("status", "succeeded", "ok"),
    [(200, True, True), (204, True, False), (302, False, False), (404, False, False)],
)
def test_an_exchange_names_its_success(
    tmp_path: Path, status: int, succeeded: bool, ok: bool
) -> None:
    exchange = Recorder(WireStore(tmp_path)).add("GET", STRATEGIES, status=status)

    assert (exchange.succeeded(), exchange.ok()) == (succeeded, ok)


def test_a_shape_spells_its_kind() -> None:
    assert shape_of("DELETE", f"{STRATEGIES}/5").kind == (
        "DELETE /users/{u}/strategies/{id}"
    )


@pytest.mark.parametrize(
    ("item", "held"),
    [({"strategyId": 5}, "5"), ({"strategyId": "5"}, "5"), ({"name": "s"}, None)],
)
def test_a_listed_strategy_names_its_id(item: JSONValue, held: str | None) -> None:
    assert strategy_of(item) == held
