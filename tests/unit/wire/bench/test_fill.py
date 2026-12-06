import asyncio
import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from tests.unit.wire.bench._fill_wire import (
    ACCOUNT,
    EMAIL,
    NIGHT,
    NOON,
    REAL_ID,
    REAL_USER,
    SEARCHES,
    FakeClock,
    Upstream,
    budget_at,
    pilot,
    run_fill,
    session_on,
    strategy_named,
    swept_every_strategy,
)
from tests.unit.wire.bench._plans import PF
from tests.unit.wire.bench._wire import SERVICE, USER, Recorder

from veupathdb.testing.wire import FAKE_USER_ID, WireStore
from veupathdb.testing.wire.__main__ import main
from veupathdb.testing.wire.bench.fill import FILL_LEFT, FillRefusedError, Limits, fill
from veupathdb.testing.wire.bench.fill_plan import ORGANISMS
from veupathdb.testing.wire.bench.plan import (
    DEFINITIONS,
    PLAN_PREFIX,
    SETUP,
    Plan,
    PlanInputs,
    load_plan,
    write_inputs,
)
from veupathdb.testing.wire.bench.wdk_bodies import ORTHOLOGS

LISTED = f"GET {REAL_USER}/strategies"


async def test_a_fill_replays_the_plan_into_the_out_store(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    budget = budget_at(tmp_path, clock)

    result = await run_fill(tmp_path, upstream, budget)

    plan = load_plan(WireStore(tmp_path / "plan"))
    out = WireStore(tmp_path / "out")
    assert result.errors == []
    assert result.stopped == ""
    assert result.remaining == []
    assert result.cassettes == len(plan.cassettes)
    assert out.cassette_ids() == WireStore(tmp_path / "plan").cassette_ids()
    assert len(upstream.sent) == plan.totals().total == budget.count()
    assert upstream.sent[-1] == LISTED
    assert swept_every_strategy(upstream)
    assert len(upstream.strategies) == 32 + 50
    assert not [d for d in upstream.deleted if d.startswith("steps/")]
    text = "".join(
        (tmp_path / "out" / "cassettes" / f"{c}.jsonl").read_text()
        for c in out.cassette_ids()
    )
    assert EMAIL not in text
    assert str(REAL_ID) not in text
    assert f"/users/{FAKE_USER_ID}/steps/5002/reports/attributesTabular" in text


async def test_a_request_over_the_cap_is_not_sent(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    plan = pilot(tmp_path / "plan")
    reserve = plan.run_bound().reserve()
    cap = reserve + 80
    budget = budget_at(tmp_path, clock, Limits(cap=cap))

    result = await run_fill(tmp_path, upstream, budget, plan)

    assert "cap" in result.stopped
    assert 80 <= len(upstream.sent) <= cap
    assert budget.count() == len(upstream.sent)
    assert upstream.strategies
    assert swept_every_strategy(upstream)
    assert upstream.sent[-1] == LISTED


def _reports_unavailable(request: httpx.Request) -> httpx.Response | None:
    return httpx.Response(503) if "/reports/" in request.url.path else None


def _posts_time_out(request: httpx.Request) -> httpx.Response | None:
    if request.method == "POST" and not request.url.path.endswith("/login"):
        message = "slow"
        raise httpx.ReadTimeout(message, request=request)
    return None


def _stopping_plan(root: Path) -> WireStore:
    store = WireStore(root)
    searches = {
        "GenesByTaxon": ["organism"],
        ORTHOLOGS: ["gene_result", "organism", "isSyntenic"],
    }
    write_inputs(
        store, PlanInputs(seed=0, organisms=list(ORGANISMS), searches=searches)
    )
    setup = Recorder(store)
    setup.add("GET", f"{SEARCHES}/{ORTHOLOGS}")
    setup.cassette(SETUP)
    definitions = Recorder(store)
    definitions.add("GET", f"{SEARCHES}/GenesByTaxon")
    definitions.cassette(DEFINITIONS)
    tree = Recorder(store)
    tree.step(1, "GenesByTaxon", {"organism": PF})
    strategy = {"name": f"{PLAN_PREFIX}s", "isSaved": False, "stepTree": {"stepId": 1}}
    tree.add("POST", f"{USER}/strategies", strategy, {"id": 7})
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
    budget = budget_at(tmp_path, clock)
    plan = load_plan(_stopping_plan(tmp_path / "p"))

    result = await run_fill(tmp_path, upstream, budget, plan)

    assert "3 answers in a row" in result.stopped
    created = f"{REAL_USER}/steps/{upstream.next_id - 1}/reports/standard"
    assert upstream.sent.count(f"POST {created}") == 3
    assert upstream.deleted == [f"strategies/{upstream.strategies[0]}"]
    swept = f"DELETE {REAL_USER}/strategies/{upstream.strategies[0]}"
    assert upstream.sent[-2:] == [swept, LISTED]
    assert budget.count() == len(upstream.sent)


async def test_three_timeouts_in_a_row_stop_the_run(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock, fail=_posts_time_out)
    budget = budget_at(tmp_path, clock)

    result = await run_fill(tmp_path, upstream, budget)

    assert "3 answers in a row" in result.stopped
    universe = f"POST {SEARCHES}/GenesByTaxon/reports/attributesTabular"
    assert upstream.sent[-4:] == [universe, universe, universe, LISTED]
    assert len(upstream.sent) == 3 + 1 + 5 + 3 + 1
    assert budget.count() == len(upstream.sent)


async def test_slow_answers_stop_the_run_and_sweep(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock, latency=lambda n: 0.1 if n <= 50 else 1.0)
    budget = budget_at(tmp_path, clock)

    result = await run_fill(tmp_path, upstream, budget)

    assert "latency" in result.stopped
    assert 58 <= len(upstream.sent) <= 70
    assert swept_every_strategy(upstream)


async def test_requests_keep_the_gap(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)

    await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    pairs = zip(upstream.at, upstream.at[1:], strict=False)
    assert min((b - a).total_seconds() for a, b in pairs) >= 0.25
    assert clock.slept


async def test_a_wrong_sha_refuses_to_start(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    budget = budget_at(tmp_path, clock)
    plan = pilot(tmp_path / "plan")

    with pytest.raises(FillRefusedError, match="approved"):
        await fill(
            plan,
            WireStore(tmp_path / "out"),
            session_on(upstream, budget),
            budget,
            "0" * 64,
            ACCOUNT,
        )
    assert upstream.sent == []


async def test_outside_the_window_the_fill_refuses_to_start(tmp_path: Path) -> None:
    clock = FakeClock(NOON)
    upstream = Upstream(clock)

    with pytest.raises(FillRefusedError, match="21:00"):
        await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))
    assert upstream.sent == []


async def test_a_second_fill_refuses_while_one_holds_the_lock(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    holder = budget_at(tmp_path, clock)

    with holder.hold(), pytest.raises(FillRefusedError, match="another fill"):
        await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))
    assert upstream.sent == []


async def test_a_window_that_closes_stops_the_run_and_sweeps(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT.replace(hour=10, minute=59, second=30))
    upstream = Upstream(clock, latency=lambda n: 0.5)

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert "window" in result.stopped
    assert upstream.strategies
    assert swept_every_strategy(upstream)


async def test_an_organism_the_site_lacks_halts_after_the_definition(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    upstream.organisms = list(ORGANISMS[:3])

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert ORGANISMS[3] in result.stopped
    assert upstream.sent == [
        f"POST {SERVICE}/login",
        f"GET {SERVICE}/users/current",
        f"GET {SERVICE}",
        f"GET {SEARCHES}/{ORTHOLOGS}",
        LISTED,
    ]


async def test_a_search_whose_parameters_moved_halts_after_the_setup(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock)
    upstream.searches["GenesByExonCount"] = ["organism", "scope", "num_exons_gte"]

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert "GenesByExonCount" in result.stopped
    assert len(upstream.sent) == 3 + 1 + 5 + 1
    assert upstream.sent[-1] == LISTED


async def test_a_delete_that_fails_is_swept_again(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    refused: list[str] = []

    def first_delete_fails(request: httpx.Request) -> httpx.Response | None:
        if request.method == "DELETE" and not refused:
            refused.append(request.url.path)
            return httpx.Response(500)
        return None

    upstream = Upstream(clock, fail=first_delete_fails)

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert result.remaining == []
    assert swept_every_strategy(upstream)
    assert upstream.sent.count(f"DELETE {refused[0]}") == 2


async def test_a_strategy_that_will_not_go_fails_loudly(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    stuck: list[str] = []

    def one_strategy_stays(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if request.method == "DELETE" and "/strategies/" in path:
            stuck.extend([] if stuck else [path])
            if path == stuck[0]:
                return httpx.Response(500)
        return None

    upstream = Upstream(clock, fail=one_strategy_stays)

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert result.remaining == [f"strategies/{stuck[0].rsplit('/', 1)[-1]}"]


async def test_a_refused_strategy_sweeps_its_steps(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    named = strategy_named("tree 000")

    def refused(request: httpx.Request) -> httpx.Response | None:
        return (
            httpx.Response(422, json={"status": "invalid"}) if named(request) else None
        )

    upstream = Upstream(clock, fail=refused)
    plan = pilot(tmp_path / "plan")
    tree = next(c for c in plan.cassettes if c.header.cassette == "bench/trees/000")
    steps = sum(e.path.endswith("/steps") for e in tree.exchanges)

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock), plan)

    error = next(e for e in result.errors if "bench/trees/000" in e)
    assert error.count("swept") == 1
    assert error.count("/steps/") == steps
    assert str(REAL_ID) not in error
    assert f"/users/{FAKE_USER_ID}/steps/" in error
    assert len([d for d in upstream.deleted if d.startswith("steps/")]) == steps
    assert swept_every_strategy(upstream)


async def test_a_strategy_whose_answer_was_lost_is_swept_at_the_end(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    upstream = Upstream(clock, lost=strategy_named("tree 000"))

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert result.remaining == []
    assert swept_every_strategy(upstream)
    lost = f"DELETE {REAL_USER}/strategies/{upstream.strategies[32]}"
    assert upstream.sent[-2:] == [LISTED, lost]


async def test_a_cancelled_fill_still_sweeps(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)

    def cancelled(request: httpx.Request) -> httpx.Response | None:
        if (
            request.url.path.endswith("/reports/standard")
            and "/steps/" in request.url.path
        ):
            raise asyncio.CancelledError
        return None

    upstream = Upstream(clock, fail=cancelled)

    with pytest.raises(asyncio.CancelledError):
        await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert upstream.sent[-1] == LISTED
    assert swept_every_strategy(upstream)


async def test_a_refused_sign_in_ends_with_a_message(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)

    def refused(request: httpx.Request) -> httpx.Response | None:
        return httpx.Response(401) if request.url.path.endswith("/login") else None

    upstream = Upstream(clock, fail=refused)

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert "sign-in" in result.stopped
    assert result.cassettes == 0
    assert (tmp_path / "out" / "manifest.json").is_file()


def test_the_fill_command_refuses_a_plan_it_was_not_approved_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WDK_TEST_EMAIL", EMAIL)
    monkeypatch.setenv("WDK_TEST_PASSWORD", "pw")
    pilot(tmp_path / "plan")

    with pytest.raises(SystemExit, match="approved"):
        main(
            [
                "bench-fill",
                f"--plan={tmp_path / 'plan'}",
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


def _left(tmp_path: Path) -> object:
    return json.loads((tmp_path / "out" / FILL_LEFT).read_text())


async def test_a_step_sweep_that_is_refused_stays_on_the_account(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    named = strategy_named("tree 000")
    refused_at: list[int] = []

    def refused(request: httpx.Request) -> httpx.Response | None:
        if named(request):
            refused_at.append(upstream.next_id)
            return httpx.Response(422, json={"status": "invalid"})
        path = request.url.path
        if refused_at and request.method == "DELETE" and "/steps/" in path:
            step = int(path.rsplit("/", 1)[-1])
            return httpx.Response(409) if step <= refused_at[0] else None
        return None

    upstream = Upstream(clock, fail=refused)

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    error = next(e for e in result.errors if "bench/trees/000" in e)
    refused_steps = [
        s.rsplit("/users/", 1)[1].split("/", 1)[1]
        for s in upstream.sent
        if s.startswith("DELETE") and "/steps/" in s
    ]
    assert refused_steps
    assert "swept" not in error
    assert error.count("answered 409") == len(refused_steps)
    assert result.remaining == refused_steps
    assert _left(tmp_path) == {"remaining": refused_steps, "possible": []}


async def test_an_interrupted_fill_reports_what_stays_on_the_account(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = FakeClock(NIGHT)

    def cancelled(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if path.endswith("/reports/standard") and "/steps/" in path:
            raise asyncio.CancelledError
        if request.method == "DELETE" and "/strategies/" in path:
            return httpx.Response(500)
        return None

    upstream = Upstream(clock, fail=cancelled)

    with pytest.raises(asyncio.CancelledError):
        await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    left = [f"strategies/{s}" for s in upstream.live]
    assert left
    stderr = capsys.readouterr().err
    assert all(s in stderr for s in left)
    assert str(REAL_ID) not in stderr
    assert (tmp_path / "out" / "manifest.json").is_file()
    assert _left(tmp_path) == {"remaining": left, "possible": []}


async def test_a_lost_step_answer_is_named_as_a_possible_step(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    hit: list[str] = []

    def lost(request: httpx.Request) -> bool:
        first = not hit
        if request.method == "POST" and request.url.path == f"{REAL_USER}/steps":
            hit.append(request.url.path)
            return first
        return False

    upstream = Upstream(clock, lost=lost)
    plan = pilot(tmp_path / "plan")
    first = next(
        (c.header.cassette, e.seq)
        for c in plan.cassettes
        for e in sorted(c.exchanges, key=lambda e: e.seq)
        if e.method == "POST" and e.path.endswith("/steps")
    )

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock), plan)

    named = f"{first[0]} seq {first[1]}"
    assert result.possible == [named]
    assert _left(tmp_path) == {"remaining": [], "possible": [named]}


async def test_five_refusals_in_a_row_stop_the_run_and_sweep(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)

    def refused(request: httpx.Request) -> httpx.Response | None:
        if request.method == "POST" and request.url.path.startswith(REAL_USER):
            return httpx.Response(400, json={"status": "bad"})
        return None

    upstream = Upstream(clock, fail=refused)

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert "5 answers in a row were 4xx" in result.stopped
    assert upstream.sent[-1] == LISTED
    refusals = [s for s in upstream.sent if s.startswith(f"POST {REAL_USER}")]
    assert len(refusals) == 5


async def test_a_run_never_sends_past_the_plan_ceiling(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)

    def refused(request: httpx.Request) -> httpx.Response | None:
        if request.method == "POST" and request.url.path == f"{REAL_USER}/strategies":
            return httpx.Response(422, json={"status": "invalid"})
        return None

    upstream = Upstream(clock, fail=refused)
    budget = budget_at(tmp_path, clock)
    plan = pilot(tmp_path / "plan")

    result = await run_fill(tmp_path, upstream, budget, plan)

    assert "ceiling" in result.stopped
    assert len(upstream.sent) <= plan.run_bound().ceiling()
    assert result.possible == []
    assert upstream.sent[-1] == LISTED
    assert result.sent == len(upstream.sent) == budget.count()


async def test_a_current_user_that_does_not_parse_ends_with_a_message(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)

    def refused(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith("/users/current"):
            return httpx.Response(403, json={"status": "forbidden"})
        return None

    upstream = Upstream(clock, fail=refused)

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert "current user" in result.stopped
    assert result.cassettes == 0
    assert (tmp_path / "out" / "manifest.json").is_file()


async def test_a_broken_counter_stops_every_send_and_reports_what_stays(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    broke: list[str] = []

    def corrupts(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if not broke and path.endswith("/reports/standard") and "/steps/" in path:
            broke.append(f"{request.method} {path}")
            (tmp_path / "counter.json").write_text("not a counter")
        return None

    upstream = Upstream(clock, fail=corrupts)

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert upstream.sent[-1] == broke[0]
    assert "counter" in result.stopped
    left = [f"strategies/{s}" for s in upstream.live]
    assert left
    assert result.remaining == left
    assert _left(tmp_path) == {"remaining": left, "possible": []}


def _first_create(plan: Plan, path: str, nth: int = 0) -> str:
    found = [
        f"{c.header.cassette} seq {e.seq}"
        for c in plan.cassettes
        for e in sorted(c.exchanges, key=lambda e: e.seq)
        if e.method == "POST" and e.path.endswith(path)
    ]
    return found[nth]


async def test_a_cancel_during_a_step_create_names_a_possible_step(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = FakeClock(NIGHT)
    minted: list[int] = []

    def cancelled(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if not minted and request.method == "POST" and path == f"{REAL_USER}/steps":
            minted.append(upstream.next_id)
            raise asyncio.CancelledError
        return None

    upstream = Upstream(clock, fail=cancelled)
    plan = pilot(tmp_path / "plan")

    with pytest.raises(asyncio.CancelledError):
        await run_fill(tmp_path, upstream, budget_at(tmp_path, clock), plan)

    named = _first_create(plan, "/steps")
    assert named in capsys.readouterr().err
    assert _left(tmp_path) == {"remaining": [], "possible": [named]}


def _lost_strategies(count: int) -> Callable[[httpx.Request], bool]:
    named = [strategy_named(f"tree {n:03d}") for n in range(count)]

    def lost(request: httpx.Request) -> bool:
        return any(name(request) for name in named)

    return lost


@pytest.mark.parametrize(
    ("listed", "problem"),
    [
        (httpx.Response(503), "could not be read"),
        (httpx.Response(200, json={"error": "unexpected"}), "does not parse"),
    ],
)
async def test_a_lost_strategy_create_is_named_when_the_list_fails(
    tmp_path: Path, listed: httpx.Response, problem: str
) -> None:
    clock = FakeClock(NIGHT)

    def unlisted(request: httpx.Request) -> httpx.Response | None:
        if request.method == "GET" and request.url.path == f"{REAL_USER}/strategies":
            return listed
        return None

    upstream = Upstream(clock, fail=unlisted, lost=_lost_strategies(1))
    plan = pilot(tmp_path / "plan")

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock), plan)

    assert result.possible == [_first_create(plan, "/strategies", 32)]
    assert result.possible[0].startswith("bench/trees/000 ")
    assert any(problem in e for e in result.errors)


async def test_the_left_file_is_written_before_the_closing_pass(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    seen: list[object] = []

    def interrupted(request: httpx.Request) -> httpx.Response | None:
        if request.method == "GET" and request.url.path == f"{REAL_USER}/strategies":
            seen.append(_left(tmp_path))
            raise KeyboardInterrupt
        return None

    upstream = Upstream(clock, fail=interrupted, lost=_lost_strategies(1))
    plan = pilot(tmp_path / "plan")

    with pytest.raises(KeyboardInterrupt):
        await run_fill(tmp_path, upstream, budget_at(tmp_path, clock), plan)

    named = _first_create(plan, "/strategies", 32)
    assert seen == [{"remaining": [], "possible": [named]}]


async def test_the_left_file_follows_each_closing_delete(tmp_path: Path) -> None:
    clock = FakeClock(NIGHT)
    listed: list[str] = []

    def interrupted(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if request.method == "GET" and path == f"{REAL_USER}/strategies":
            listed.extend(f"strategies/{s}" for s in upstream.live)
        if listed and request.method == "DELETE" and path.endswith(listed[1]):
            raise KeyboardInterrupt
        return None

    upstream = Upstream(clock, fail=interrupted, lost=_lost_strategies(2))
    plan = pilot(tmp_path / "plan")

    with pytest.raises(KeyboardInterrupt):
        await run_fill(tmp_path, upstream, budget_at(tmp_path, clock), plan)

    assert len(listed) == 2
    assert _left(tmp_path) == {
        "remaining": [listed[1]],
        "possible": [
            _first_create(plan, "/strategies", 32),
            _first_create(plan, "/strategies", 33),
        ],
    }


async def test_a_cancel_during_a_cassette_sweep_names_the_steps_left(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    clock = FakeClock(NIGHT)
    named = strategy_named("tree 000")
    since: list[str] = []
    tree: list[str] = []
    cancelled: list[str] = []

    def refused(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if request.method == "POST" and path == f"{REAL_USER}/steps":
            since.append(f"steps/{upstream.next_id + 1}")
        if named(request):
            tree.extend(since)
            return httpx.Response(422, json={"status": "invalid"})
        if request.method == "POST" and path == f"{REAL_USER}/strategies":
            since.clear()
        if tree and not cancelled and request.method == "DELETE":
            cancelled.append(path)
            raise asyncio.CancelledError
        return None

    upstream = Upstream(clock, fail=refused)

    with pytest.raises(asyncio.CancelledError):
        await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert len(tree) == 5
    assert cancelled[0].endswith(tree[0])
    stderr = capsys.readouterr().err
    assert all(step in stderr for step in tree)
    assert _left(tmp_path) == {"remaining": tree, "possible": []}


async def test_the_left_file_holds_a_sweep_before_its_first_delete(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    posts: list[str] = []
    seen: list[object] = []

    def cancelled(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if request.method == "POST" and path == f"{REAL_USER}/steps":
            posts.append(f"steps/{upstream.next_id + 1}")
            if len(posts) == 2:
                upstream.next_id += 1
                raise asyncio.CancelledError
        if len(posts) == 2 and not seen and request.method == "DELETE":
            seen.append(_left(tmp_path))
        return None

    upstream = Upstream(clock, fail=cancelled)
    plan = pilot(tmp_path / "plan")

    with pytest.raises(asyncio.CancelledError):
        await run_fill(tmp_path, upstream, budget_at(tmp_path, clock), plan)

    assert seen == [
        {"remaining": [posts[0]], "possible": [_first_create(plan, "/steps", 1)]}
    ]


async def test_a_fill_replaces_an_earlier_left_file_at_its_start(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    out = tmp_path / "out"
    out.mkdir()
    (out / FILL_LEFT).write_text('{"remaining": ["strategies/1"], "possible": []}')
    seen: list[object] = []

    def watched(request: httpx.Request) -> httpx.Response | None:
        if not seen and request.url.path.endswith("/login"):
            seen.append(_left(tmp_path))
        return None

    upstream = Upstream(clock, fail=watched)

    await run_fill(tmp_path, upstream, budget_at(tmp_path, clock))

    assert seen == [{"remaining": [], "possible": []}]


async def test_a_long_pause_ends_the_closing_sweep_and_leaves_the_rest(
    tmp_path: Path,
) -> None:
    clock = FakeClock(NIGHT)
    listed: list[str] = []
    deletes: list[str] = []

    def paused(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path
        if request.method == "GET" and path == f"{REAL_USER}/strategies":
            listed.extend(f"strategies/{s}" for s in upstream.live)
        if listed and request.method == "DELETE":
            deletes.append(path)
            return httpx.Response(503, headers={"Retry-After": "86400"})
        return None

    upstream = Upstream(clock, fail=paused, lost=_lost_strategies(2))
    plan = pilot(tmp_path / "plan")

    result = await run_fill(tmp_path, upstream, budget_at(tmp_path, clock), plan)

    assert len(listed) == 2
    assert len(deletes) == 1
    assert 86400.0 not in clock.slept
    assert result.remaining == listed
    assert _left(tmp_path) == {
        "remaining": listed,
        "possible": [
            _first_create(plan, "/strategies", 32),
            _first_create(plan, "/strategies", 33),
        ],
    }
