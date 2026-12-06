import asyncio
from collections import Counter
from collections.abc import Callable
from datetime import timedelta
from email.utils import format_datetime
from importlib.metadata import version
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from tests.unit.wire.bench._fill_wire import EMAIL, NIGHT, FakeClock, budget_at, pilot

from veupathdb.settings import (
    VEuPathDBSettings,
    use_veupathdb_settings_source,
    veupathdb_settings_source,
)
from veupathdb.testing.wire.__main__ import main
from veupathdb.testing.wire.bench.fill import (
    Budget,
    BudgetStopError,
    Limits,
    fill_client,
)
from veupathdb.testing.wire.bench.fill_pace import Pace, Site

Answer = Callable[[httpx.Request], httpx.Response]
_SITES = ["qa.plasmodb.org", "qa.toxodb.org", "qa.fungidb.org", "qa.cryptodb.org"]


def _answers(*answers: httpx.Response) -> tuple[Answer, list[httpx.Request]]:
    sent: list[httpx.Request] = []
    queued = list(answers)

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return queued.pop(0) if queued else httpx.Response(200)

    return answer, sent


async def _get(
    budget: Budget, answer: Answer, url: str = f"https://{_SITES[0]}/a"
) -> httpx.Response:
    async with fill_client(budget, httpx.MockTransport(answer)) as client:
        return await client.get(url)


async def test_the_fill_names_itself_in_the_user_agent(tmp_path: Path) -> None:
    budget = budget_at(tmp_path, FakeClock(NIGHT))
    answer, sent = _answers()

    with budget.hold():
        await _get(budget, answer)

    assert sent[0].headers["User-Agent"] == (
        f"veupathdb-py/{version('veupathdb-py')} strategist-benchmark-fill "
        "(+https://github.com/VEuPathDB/pathfinder-app)"
    )


async def test_a_429_waits_the_seconds_its_retry_after_names(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    answer, sent = _answers(httpx.Response(429, headers={"Retry-After": "7"}))

    with budget.hold():
        answered = await _get(budget, answer)

    assert (answered.status_code, len(sent), clock.slept) == (200, 2, [7.0])


async def test_a_503_waits_until_the_date_its_retry_after_names(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    until = format_datetime(NIGHT + timedelta(seconds=90), usegmt=True)
    answer, sent = _answers(httpx.Response(503, headers={"Retry-After": until}))

    with budget.hold():
        answered = await _get(budget, answer)

    assert (answered.status_code, len(sent), clock.slept) == (200, 2, [90.0])


async def test_throttles_without_retry_after_back_off_from_30_s(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    answer, sent = _answers(*[httpx.Response(429) for _ in range(4)])

    with budget.hold():
        answered = await _get(budget, answer)

    assert (answered.status_code, len(sent)) == (200, 5)
    assert clock.slept == [30.0, 60.0, 120.0, 240.0]


def test_a_backoff_is_at_most_ten_minutes() -> None:
    pace = Pace(FakeClock(NIGHT), 0.25)
    site = Site(throttles=6)

    assert pace.backoff(site, httpx.Response(429)) == 600.0


async def test_three_503s_still_stop_the_run(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    answer, sent = _answers(*[httpx.Response(503) for _ in range(5)])

    with budget.hold():
        answered = await _get(budget, answer)

    assert (answered.status_code, len(sent), clock.slept) == (503, 3, [30.0, 60.0])
    assert "5xx" in budget.stopped


async def test_a_throttle_doubles_the_sites_gap_for_100_requests(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    answer, _ = _answers(httpx.Response(429, headers={"Retry-After": "1"}))

    with budget.hold():
        async with fill_client(budget, httpx.MockTransport(answer)) as client:
            await client.get(f"https://{_SITES[0]}/a")
            slowed = len(clock.slept)
            for _ in range(99):
                await client.get(f"https://{_SITES[0]}/a")
            other = len(clock.slept)
            await client.get(f"https://{_SITES[1]}/a")
            await client.get(f"https://{_SITES[0]}/a")

    assert clock.slept[:slowed] == [1.0]
    assert clock.slept[slowed:other] == [0.5] * 99
    assert clock.slept[other:] == [0.25]


async def test_each_site_keeps_its_own_gap(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    answer, _ = _answers()

    with budget.hold():
        async with fill_client(budget, httpx.MockTransport(answer)) as client:
            await client.get(f"https://{_SITES[0]}/a")
            await client.get(f"https://{_SITES[1]}/a")
            await client.get(f"https://{_SITES[0]}/a")

    assert clock.slept == [0.25]


async def test_one_request_per_site_and_three_across_sites_are_in_flight(
    tmp_path: Path,
) -> None:
    budget = budget_at(tmp_path, FakeClock(NIGHT))
    flying: Counter[str] = Counter()
    most: Counter[str] = Counter()

    async def answer(request: httpx.Request) -> httpx.Response:
        for key in (request.url.host, "all"):
            flying[key] += 1
            most[key] = max(most[key], flying[key])
        for _ in range(3):
            await asyncio.sleep(0)
        for key in (request.url.host, "all"):
            flying[key] -= 1
        return httpx.Response(200)

    with budget.hold():
        async with fill_client(budget, httpx.MockTransport(answer)) as client:
            await asyncio.gather(
                *[client.get(f"https://{site}/a") for site in _SITES * 3]
            )

    assert most["all"] == 3
    assert {most[site] for site in _SITES} == {1}


def test_the_day_cap_is_at_most_35000() -> None:
    assert Limits().cap == 10_000
    assert Limits(cap=35_000).cap == 35_000
    with pytest.raises(ValidationError):
        Limits(cap=35_001)


def _fill_command(tmp_path: Path, cap: str) -> None:
    pilot(tmp_path / "plan")
    main(
        [
            "bench-fill",
            f"--plan={tmp_path / 'plan'}",
            f"--out={tmp_path / 'out'}",
            f"--approved={'0' * 64}",
            f"--counter={tmp_path / 'counter.json'}",
            f"--day-cap={cap}",
        ]
    )


@pytest.fixture
def account(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WDK_TEST_EMAIL", EMAIL)
    monkeypatch.setenv("WDK_TEST_PASSWORD", "pw")


@pytest.mark.usefixtures("account")
def test_the_fill_command_takes_a_day_cap_of_35000(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="approved"):
        _fill_command(tmp_path, "35000")


@pytest.mark.usefixtures("account")
def test_the_fill_command_refuses_a_day_cap_over_35000(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as stopped:
        _fill_command(tmp_path, "35001")

    assert stopped.value.code == 2
    assert "less than or equal to 35000" in capsys.readouterr().err


async def test_the_user_agent_ignores_an_overriding_setting(tmp_path: Path) -> None:
    previous = veupathdb_settings_source()
    host = VEuPathDBSettings(veupathdb_user_agent="Strategist/9 (+https://e.org)")
    use_veupathdb_settings_source(lambda: host)
    budget = budget_at(tmp_path, FakeClock(NIGHT))
    answer, sent = _answers()

    try:
        with budget.hold():
            await _get(budget, answer)
    finally:
        use_veupathdb_settings_source(previous)

    assert sent[0].headers["User-Agent"] == (
        f"veupathdb-py/{version('veupathdb-py')} strategist-benchmark-fill "
        "(+https://github.com/VEuPathDB/pathfinder-app)"
    )


@pytest.mark.parametrize(
    ("past_setup", "reason"),
    [
        (False, f"5 throttles in a row from {_SITES[0]}"),
        (True, "5 answers in a row were 4xx"),
    ],
)
async def test_five_throttles_in_a_row_on_a_site_stop_the_run(
    tmp_path: Path, past_setup: bool, reason: str
) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    if past_setup:
        budget.past_setup()
    answer, sent = _answers(
        *[httpx.Response(429, headers={"Retry-After": "0"}) for _ in range(9)]
    )

    with budget.hold():
        answered = await _get(budget, answer)

    assert (answered.status_code, len(sent)) == (429, 5)
    assert budget.stopped == reason


async def test_a_retry_after_over_ten_minutes_stops_the_run(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    answer, sent = _answers(httpx.Response(503, headers={"Retry-After": "601"}))

    with budget.hold():
        answered = await _get(budget, answer)

    assert (answered.status_code, len(sent), clock.slept) == (503, 1, [])
    assert budget.stopped == f"{_SITES[0]} asks for a pause of 601 s"


async def test_a_throttle_at_the_cap_stops_before_its_wait(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock, Limits(cap=2))
    answer, sent = _answers(*[httpx.Response(429) for _ in range(5)])

    with budget.hold():
        answered = await _get(budget, answer)

    assert (answered.status_code, len(sent), clock.slept) == (429, 2, [30.0])
    assert "cap of 2" in budget.stopped


@pytest.mark.parametrize("closing", [False, True])
async def test_a_long_pause_ends_a_sweep_request_without_its_wait(
    tmp_path: Path, closing: bool
) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    budget.past_setup()
    if closing:
        budget.close_out()
    answer, sent = _answers(httpx.Response(503, headers={"Retry-After": "86400"}))
    method = "GET" if closing else "DELETE"

    with budget.hold():
        async with fill_client(budget, httpx.MockTransport(answer)) as client:
            answered = await client.request(method, f"https://{_SITES[0]}/s/5")
            with pytest.raises(BudgetStopError):
                await client.request(method, f"https://{_SITES[0]}/s/6")

    assert (answered.status_code, len(sent), clock.slept) == (503, 1, [])
    assert budget.stopped == f"{_SITES[0]} asks for a pause of 86400 s"
    assert budget.count() == 1


@pytest.mark.parametrize(
    ("closing", "reason"),
    [
        (False, f"5 throttles in a row from {_SITES[0]}"),
        (True, "5 answers in a row were 4xx"),
    ],
)
async def test_five_throttles_end_a_sweep_on_that_site(
    tmp_path: Path, closing: bool, reason: str
) -> None:
    clock = FakeClock(NIGHT)
    budget = budget_at(tmp_path, clock)
    budget.past_setup()
    if closing:
        budget.close_out()
    answer, sent = _answers(*[httpx.Response(429) for _ in range(9)])
    method = "GET" if closing else "DELETE"

    with budget.hold():
        async with fill_client(budget, httpx.MockTransport(answer)) as client:
            answered = await client.request(method, f"https://{_SITES[0]}/s/5")

    assert (answered.status_code, len(sent)) == (429, 5)
    assert budget.stopped == reason
    assert budget.count() == 5
