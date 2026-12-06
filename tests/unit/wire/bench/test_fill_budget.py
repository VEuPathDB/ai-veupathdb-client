import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from tests.unit.wire.bench._fill_wire import (
    NIGHT,
    NOON,
    SATURDAY_NOON,
    FakeClock,
    budget_at,
)
from tests.unit.wire.bench._wire import PLASMO, SERVICE

from veupathdb.testing.wire.bench.fill import (
    BudgetBusyError,
    BudgetStopError,
    BudgetTransport,
    Limits,
)
from veupathdb.testing.wire.bench.plan import RunBound


async def test_the_counter_survives_a_restart(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    first = budget_at(tmp_path, clock)
    with first.hold():
        for _ in range(3):
            await first.admit("GET")
            first.record("GET", 200, 0.1)

    assert budget_at(tmp_path, clock).count() == 3


async def test_the_cap_holds_across_two_budgets_on_one_file(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    limits = Limits(cap=3)
    first = budget_at(tmp_path, clock, limits)
    second = budget_at(tmp_path, clock, limits)
    for budget in (first, second, first):
        with budget.hold():
            await budget.admit("GET")

    with second.hold(), pytest.raises(BudgetStopError, match="cap"):
        await second.admit("GET")
    with first.hold(), pytest.raises(BudgetStopError, match="cap"):
        await first.admit("DELETE")
    assert second.count() == 3


async def test_a_second_budget_waits_for_none_while_the_first_holds(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    first, second = budget_at(tmp_path, clock), budget_at(tmp_path, clock)

    with first.hold(), pytest.raises(BudgetBusyError), second.hold():
        pass
    with second.hold():
        await second.admit("GET")


async def test_a_budget_not_held_sends_nothing(tmp_path: Path) -> None:
    budget = budget_at(tmp_path, FakeClock(NIGHT))

    with pytest.raises(BudgetStopError, match="lock"):
        await budget.admit("GET")
    assert budget.count() == 0


async def test_the_cap_keeps_the_plan_room_for_sweeps_and_the_closing(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock, Limits(cap=4))
    budget.bound = RunBound(total=100, sweeps=1, closing=1)
    with budget.hold():
        await budget.admit("GET")
        await budget.admit("POST")
        with pytest.raises(BudgetStopError, match="cap"):
            await budget.admit("POST")
        await budget.admit("DELETE")
        with pytest.raises(BudgetStopError, match="cap"):
            await budget.admit("DELETE")
        budget.close_out()
        await budget.admit("GET")

    assert budget.count() == 4


async def test_the_cap_counts_a_rolling_day(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    with budget.hold():
        await budget.admit("GET")

    clock.at += timedelta(hours=23)
    assert budget.count() == 1
    clock.at += timedelta(hours=2)
    assert budget.count() == 0


class _Stalled(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        message = "the body stalled"
        raise httpx.ReadTimeout(message)
        yield b""


def _cancelled(request: httpx.Request) -> httpx.Response:
    del request
    raise asyncio.CancelledError


def _undecodable(request: httpx.Request) -> httpx.Response:
    message = "the body does not decode"
    raise httpx.DecodingError(message, request=request)


def _stalled(request: httpx.Request) -> httpx.Response:
    del request
    return httpx.Response(200, stream=_Stalled())


@pytest.mark.parametrize(
    ("answer", "raised"),
    [
        (_cancelled, asyncio.CancelledError),
        (_undecodable, httpx.DecodingError),
        (_stalled, httpx.ReadTimeout),
    ],
)
async def test_a_request_is_counted_before_it_is_sent(
    tmp_path: Path,
    answer: Callable[[httpx.Request], httpx.Response],
    raised: type[BaseException],
) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock, Limits(failures=1))
    transport = BudgetTransport(budget, httpx.MockTransport(answer))

    with budget.hold():
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(raised):
                await client.get(f"https://{PLASMO}{SERVICE}")

    assert budget.count() == 1


@pytest.mark.parametrize(
    ("at", "open_"),
    [
        (NIGHT, True),
        (NOON, False),
        (SATURDAY_NOON, True),
        (datetime(2026, 12, 8, 2, 0, tzinfo=UTC), True),
        (datetime(2026, 12, 8, 1, 59, tzinfo=UTC), False),
        (datetime(2026, 12, 8, 11, 0, tzinfo=UTC), False),
    ],
)
def test_the_window_is_off_hours_eastern_or_a_weekend(
    tmp_path: Path, at: datetime, open_: bool
) -> None:
    assert budget_at(tmp_path, FakeClock(at)).window_open() is open_


async def test_the_latency_stop_reads_the_last_twenty(tmp_path: Path) -> None:
    budget = budget_at(tmp_path, FakeClock(NIGHT))
    for _ in range(50):
        budget.record("GET", 200, 0.1)
    for _ in range(9):
        budget.record("GET", 200, 1.0)
    assert budget.stopped == ""

    budget.record("GET", 200, 1.0)

    assert "last 20" in budget.stopped


async def test_five_refusals_in_a_row_stop_the_run_once_the_setup_is_past(
    tmp_path: Path,
) -> None:
    budget = budget_at(tmp_path, FakeClock(NIGHT))
    for _ in range(5):
        budget.record("GET", 404, 0.1)
    assert budget.stopped == ""

    budget.past_setup()
    for _ in range(4):
        budget.record("POST", 422, 0.1)
        budget.record("DELETE", 204, 0.1)
    assert budget.stopped == ""

    budget.record("GET", 400, 0.1)

    assert "5 answers in a row were 4xx" in budget.stopped


async def test_an_answer_that_is_not_4xx_ends_the_refusal_run(tmp_path: Path) -> None:
    budget = budget_at(tmp_path, FakeClock(NIGHT))
    budget.past_setup()
    for status in (422, 422, 422, 422, 200, 422, 422, 422, 422):
        budget.record("POST", status, 0.1)

    assert budget.stopped == ""


async def test_the_run_bound_keeps_room_for_sweeps_and_the_closing(
    tmp_path: Path,
) -> None:
    budget = budget_at(tmp_path, FakeClock(NIGHT))
    budget.bound = RunBound(total=2, sweeps=1, closing=1)
    with budget.hold():
        await budget.admit("GET")
        await budget.admit("POST")
        with pytest.raises(BudgetStopError, match="ceiling of 4"):
            await budget.admit("GET")
        await budget.admit("DELETE")
        with pytest.raises(BudgetStopError, match="ceiling of 4"):
            await budget.admit("DELETE")
        budget.close_out()
        await budget.admit("GET")
        with pytest.raises(BudgetStopError, match="ceiling of 4"):
            await budget.admit("DELETE")

    assert budget.count() == 4


async def test_a_broken_counter_stops_every_later_request(tmp_path: Path) -> None:
    budget = budget_at(tmp_path, FakeClock(NIGHT))
    with budget.hold():
        await budget.admit("GET")
        budget.path.write_text("not a counter")
        with pytest.raises(BudgetStopError, match="counter"):
            await budget.admit("GET")
        budget.path.write_text('{"sent": []}')
        budget.close_out()
        with pytest.raises(BudgetStopError, match="counter"):
            await budget.admit("DELETE")

    assert "counter" in budget.stopped
