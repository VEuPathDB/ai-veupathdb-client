import json
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
import pytest
from pydantic import SecretStr
from tests.unit.wire.bench._wire import PLASMO, SERVICE, USER, Recorder

from veupathdb.testing.wire import FAKE_USER_ID, WireStore
from veupathdb.testing.wire.__main__ import main
from veupathdb.testing.wire.bench.fill import (
    Account,
    Budget,
    BudgetStop,
    BudgetTransport,
    FillRefusedError,
    FillResult,
    Limits,
    fill,
)
from veupathdb.testing.wire.bench.fill_plan import (
    ORGANISMS,
    SETUP,
    LeafSpec,
    PlanInputs,
    dry_run,
    pilot_plan,
    plan_cassettes,
    write_inputs,
)
from veupathdb.testing.wire.refresh import WdkSession

REAL_ID = 31337
EMAIL = "acct@example.org"
REGISTERED = jwt.encode(
    {"sub": "1", "is_guest": False, "exp": 4102444800}, "k" * 32, algorithm="HS256"
)
NIGHT = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
NOON = datetime(2026, 12, 8, 17, 0, tzinfo=UTC)
SATURDAY_NOON = datetime(2026, 12, 12, 17, 0, tzinfo=UTC)
PF = '["Plasmodium falciparum 3D7"]'
RECORDED = [
    LeafSpec(
        search="GenesWithSignalPeptide",
        parameters={"organism": PF, "signalp_version": "SignalP-6.0"},
    ),
    LeafSpec(
        search="GenesByTransmembraneDomains",
        parameters={"max_tm": "99", "min_tm": "2", "organism": PF},
    ),
]
REAL_USER = f"{SERVICE}/users/{REAL_ID}"


class FakeClock:
    def __init__(self, at: datetime) -> None:
        self.at = at
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self.at

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.at += timedelta(seconds=seconds)


def _definition(organisms: list[str]) -> dict[str, object]:
    return {
        "searchData": {
            "urlSegment": "GenesByOrthologs",
            "paramNames": ["gene_result", "organism", "isSyntenic"],
            "parameters": [
                {"name": "gene_result", "type": "input-step", "vocabulary": None},
                {
                    "name": "organism",
                    "type": "multi-pick-vocabulary",
                    "vocabulary": {
                        "data": {"display": "@@fake@@", "term": "@@fake@@"},
                        "children": [
                            {"data": {"display": o, "term": o}, "children": []}
                            for o in organisms
                        ],
                    },
                },
                {
                    "name": "isSyntenic",
                    "type": "single-pick-vocabulary",
                    "vocabulary": [["yes", "yes", None], ["no", "no", None]],
                },
            ],
        }
    }


Failure = Callable[[httpx.Request], httpx.Response | None]


class Upstream:
    def __init__(
        self,
        clock: FakeClock,
        organisms: list[str] | None = None,
        fail: Failure | None = None,
        latency: Callable[[int], float] | None = None,
    ) -> None:
        self.clock = clock
        self.organisms = list(ORGANISMS) if organisms is None else organisms
        self.fail = fail
        self.latency = latency
        self.next_id = 5000
        self.sent: list[str] = []
        self.at: list[datetime] = []
        self.strategies: list[str] = []
        self.deleted: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(f"{request.method} {request.url.path}")
        self.at.append(self.clock.now())
        if self.latency is not None:
            self.clock.at += timedelta(seconds=self.latency(len(self.sent)))
        failed = self.fail(request) if self.fail is not None else None
        return failed or self._answer(request, request.url.path)

    def _answer(self, request: httpx.Request, path: str) -> httpx.Response:
        fixed = {
            f"{SERVICE}/login": httpx.Response(
                204, headers={"set-cookie": f"Authorization={REGISTERED}; Path=/"}
            ),
            f"{SERVICE}/users/current": httpx.Response(
                200, json={"id": REAL_ID, "email": EMAIL, "isGuest": False}
            ),
            SERVICE: httpx.Response(200, json={"buildNumber": 70}),
            f"{SERVICE}/record-types/transcript/searches/GenesByOrthologs": httpx.Response(
                200, json=_definition(self.organisms)
            ),
        }
        return fixed.get(path) or self._user(request, path)

    def _user(self, request: httpx.Request, path: str) -> httpx.Response:
        if request.method == "POST" and path in {
            f"{REAL_USER}/steps",
            f"{REAL_USER}/strategies",
        }:
            self.next_id += 1
            if path.endswith("strategies"):
                self.strategies.append(str(self.next_id))
            return httpx.Response(200, json={"id": self.next_id})
        if request.method == "DELETE":
            self.deleted.append(path.removeprefix(f"{REAL_USER}/"))
            return httpx.Response(204)
        return httpx.Response(200, json={"meta": {"totalCount": 0}, "records": []})


def _budget(tmp_path: Path, clock: FakeClock, limits: Limits | None = None) -> Budget:
    return Budget(tmp_path / "counter.json", clock, limits or Limits())


def _session(upstream: Upstream, budget: Budget) -> WdkSession:
    transport = BudgetTransport(budget, httpx.MockTransport(upstream))
    return WdkSession(
        {PLASMO: f"https://{PLASMO}{SERVICE}"}, httpx.AsyncClient(transport=transport)
    )


ACCOUNT = Account(email=EMAIL, password=SecretStr("pw"), host=PLASMO)


async def _fill(
    tmp_path: Path, upstream: Upstream, budget: Budget, plan: WireStore | None = None
) -> FillResult:
    plan = plan or pilot_plan(tmp_path / "plan", 1, RECORDED)
    return await fill(
        plan,
        WireStore(tmp_path / "out"),
        _session(upstream, budget),
        budget,
        dry_run(plan).sha256,
        ACCOUNT,
    )


def _swept_every_strategy(upstream: Upstream) -> bool:
    deleted = sorted(d for d in upstream.deleted if d.startswith("strategies/"))
    return deleted == sorted(f"strategies/{s}" for s in upstream.strategies)


async def test_a_fill_replays_the_plan_into_the_out_store(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    budget = _budget(tmp_path, clock)

    result = await _fill(tmp_path, upstream, budget)

    plan = WireStore(tmp_path / "plan")
    out = WireStore(tmp_path / "out")
    assert result.errors == []
    assert result.stopped == ""
    assert result.cassettes == len(plan_cassettes(plan))
    assert out.cassette_ids() == plan.cassette_ids()
    assert len(upstream.sent) == dry_run(plan).total == budget.count()
    assert _swept_every_strategy(upstream)
    assert len(upstream.strategies) == 32 + 50
    assert not [d for d in upstream.deleted if d.startswith("steps/")]
    text = "".join(
        (tmp_path / "out" / "cassettes" / f"{c}.jsonl").read_text()
        for c in out.cassette_ids()
    )
    assert EMAIL not in text
    assert str(REAL_ID) not in text
    assert f"/users/{FAKE_USER_ID}/steps/5002/reports/attributesTabular" in text


async def test_the_counter_survives_a_restart(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    first = _budget(tmp_path, clock)
    for _ in range(3):
        await first.admit("GET")
        first.record(200, 0.1)

    assert _budget(tmp_path, clock).count() == 3


async def test_the_cap_holds_across_two_budgets_on_one_file(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    limits = Limits(cap=3, reserve=0)
    first, second = _budget(tmp_path, clock, limits), _budget(tmp_path, clock, limits)
    for budget in (first, second, first):
        await budget.admit("GET")
        budget.record(200, 0.1)

    with pytest.raises(BudgetStop, match="cap"):
        await second.admit("GET")
    with pytest.raises(BudgetStop, match="cap"):
        await first.admit("DELETE")
    assert second.count() == 3


async def test_the_reserve_keeps_room_for_a_sweep(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    budget = _budget(tmp_path, clock, Limits(cap=2, reserve=1))
    await budget.admit("GET")
    budget.record(200, 0.1)

    with pytest.raises(BudgetStop, match="cap"):
        await budget.admit("POST")
    await budget.admit("DELETE")


async def test_a_request_over_the_cap_is_not_sent(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    budget = _budget(tmp_path, clock, Limits(cap=40, reserve=5))

    result = await _fill(tmp_path, upstream, budget)

    assert "cap" in result.stopped
    assert 35 <= len(upstream.sent) <= 40
    assert budget.count() == len(upstream.sent)
    assert upstream.strategies
    assert _swept_every_strategy(upstream)


def _reports_unavailable(request: httpx.Request) -> httpx.Response | None:
    return httpx.Response(503) if "/reports/" in request.url.path else None


def _posts_time_out(request: httpx.Request) -> httpx.Response | None:
    if request.method == "POST" and not request.url.path.endswith("/login"):
        message = "slow"
        raise httpx.ReadTimeout(message, request=request)
    return None


def _stopping_plan(root: Path) -> WireStore:
    store = WireStore(root)
    write_inputs(store, PlanInputs(seed=0, organisms=list(ORGANISMS)))
    setup = Recorder(store)
    setup.add("GET", f"{SERVICE}/record-types/transcript/searches/GenesByOrthologs")
    setup.cassette(SETUP)
    tree = Recorder(store)
    tree.step(1, "GenesByTaxon", {"organism": PF})
    tree.add(
        "POST",
        f"{USER}/strategies",
        {"name": "s", "isSaved": False, "stepTree": {"stepId": 1}},
        {"id": 7},
    )
    for _ in range(4):
        tree.add("POST", f"{USER}/steps/1/reports/standard", {"reportConfig": {}})
    tree.add("DELETE", f"{USER}/strategies/7", status=204)
    tree.cassette("bench/trees/000")
    after = Recorder(store)
    after.step(1, "GenesByTaxon", {"organism": PF})
    after.cassette("bench/trees/001")
    return store


async def test_three_5xx_in_a_row_stop_the_run_and_sweep(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock, fail=_reports_unavailable)
    budget = _budget(tmp_path, clock)

    result = await _fill(tmp_path, upstream, budget, _stopping_plan(tmp_path / "p"))

    assert "3 answers in a row" in result.stopped
    created = f"{REAL_USER}/steps/{upstream.next_id - 1}/reports/standard"
    assert upstream.sent.count(f"POST {created}") == 3
    assert upstream.deleted == [f"strategies/{upstream.strategies[0]}"]
    swept = f"DELETE {REAL_USER}/strategies/{upstream.strategies[0]}"
    assert upstream.sent[-1] == swept
    assert budget.count() == len(upstream.sent)


async def test_three_timeouts_in_a_row_stop_the_run(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock, fail=_posts_time_out)
    budget = _budget(tmp_path, clock)

    result = await _fill(tmp_path, upstream, budget)

    assert "3 answers in a row" in result.stopped
    universe = f"POST {SERVICE}/record-types/transcript/searches/GenesByTaxon"
    assert upstream.sent[-3:] == [f"{universe}/reports/attributesTabular"] * 3
    assert len(upstream.sent) == 3 + 4 + 3
    assert budget.count() == len(upstream.sent)


async def test_slow_answers_stop_the_run_and_sweep(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock, latency=lambda n: 0.1 if n <= 50 else 1.0)
    budget = _budget(tmp_path, clock)

    result = await _fill(tmp_path, upstream, budget)

    assert "latency" in result.stopped
    assert 70 <= len(upstream.sent) <= 90
    assert _swept_every_strategy(upstream)


async def test_requests_keep_the_gap(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    budget = _budget(tmp_path, clock)

    await _fill(tmp_path, upstream, budget)

    gaps = [
        (b - a).total_seconds()
        for a, b in zip(upstream.at, upstream.at[1:], strict=False)
    ]
    assert min(gaps) >= 0.25
    assert clock.slept


async def test_a_wrong_sha_refuses_to_start(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    budget = _budget(tmp_path, clock)
    plan = pilot_plan(tmp_path / "plan", 1, RECORDED)

    with pytest.raises(FillRefusedError, match="approved"):
        await fill(
            plan,
            WireStore(tmp_path / "out"),
            _session(upstream, budget),
            budget,
            "0" * 64,
            ACCOUNT,
        )
    assert upstream.sent == []


async def test_outside_the_window_the_fill_refuses_to_start(tmp_path: Path) -> None:
    clock = FakeClock(NOON)
    upstream = Upstream(clock)
    budget = _budget(tmp_path, clock)

    with pytest.raises(FillRefusedError, match="21:00"):
        await _fill(tmp_path, upstream, budget)
    assert upstream.sent == []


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
    assert _budget(tmp_path, FakeClock(at)).window_open() is open_


async def test_a_window_that_closes_stops_the_run_and_sweeps(tmp_path: Path) -> None:
    clock = FakeClock(datetime(2026, 12, 8, 10, 59, 30, tzinfo=UTC))
    upstream = Upstream(clock, latency=lambda n: 0.5)
    budget = _budget(tmp_path, clock)

    result = await _fill(tmp_path, upstream, budget)

    assert "window" in result.stopped
    assert upstream.strategies
    assert _swept_every_strategy(upstream)


async def test_an_organism_the_site_lacks_halts_after_the_definition(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock, organisms=list(ORGANISMS[:3]))
    budget = _budget(tmp_path, clock)

    result = await _fill(tmp_path, upstream, budget)

    assert ORGANISMS[3] in result.stopped
    assert upstream.sent == [
        f"POST {SERVICE}/login",
        f"GET {SERVICE}/users/current",
        f"GET {SERVICE}",
        f"GET {SERVICE}/record-types/transcript/searches/GenesByOrthologs",
    ]


def test_the_fill_command_refuses_a_plan_it_was_not_approved_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WDK_TEST_EMAIL", EMAIL)
    monkeypatch.setenv("WDK_TEST_PASSWORD", "pw")
    plan = pilot_plan(tmp_path / "plan", 1, RECORDED)

    with pytest.raises(SystemExit, match="approved"):
        main(
            [
                "bench-fill",
                f"--plan={plan.root}",
                f"--out={tmp_path / 'out'}",
                f"--approved={'0' * 64}",
                f"--counter={tmp_path / 'counter.json'}",
            ]
        )


def test_the_fill_command_needs_the_account_in_the_shell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("WDK_TEST_EMAIL", raising=False)
    monkeypatch.delenv("WDK_TEST_PASSWORD", raising=False)

    with pytest.raises(SystemExit, match="WDK_TEST_EMAIL"):
        main(
            [
                "bench-fill",
                f"--plan={tmp_path}",
                f"--out={tmp_path / 'out'}",
                f"--approved={'0' * 64}",
            ]
        )


def test_the_written_counter_is_json_per_eastern_day(tmp_path: Path) -> None:
    clock = FakeClock(datetime(2026, 12, 8, 4, 0, tzinfo=UTC))
    budget = _budget(tmp_path, clock)
    budget.record(200, 0.1)

    assert json.loads((tmp_path / "counter.json").read_text()) == {
        "days": {"2026-12-07": 1}
    }


class _StalledBody(httpx.AsyncByteStream):
    async def __aiter__(self) -> AsyncIterator[bytes]:
        message = "the body stalled"
        raise httpx.ReadTimeout(message)
        yield b""


async def test_a_body_that_times_out_counts_as_a_failure(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    budget = _budget(tmp_path, clock, Limits(failures=1))
    transport = BudgetTransport(
        budget,
        httpx.MockTransport(lambda r: httpx.Response(200, stream=_StalledBody())),
    )

    async with httpx.AsyncClient(transport=transport) as client:
        with pytest.raises(httpx.ReadTimeout):
            await client.get(f"https://{PLASMO}{SERVICE}")

    assert "1 answers in a row" in budget.stopped
    assert budget.count() == 1
