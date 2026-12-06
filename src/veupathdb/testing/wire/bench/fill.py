from __future__ import annotations

import asyncio
import fcntl
import re
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Protocol
from zoneinfo import ZoneInfo

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    TypeAdapter,
    ValidationError,
)

from veupathdb.domain.parameters.wdk_vocab import WDKVocabulary, flatten_vocab
from veupathdb.testing.wire.bench.plan import (
    DEFINITIONS,
    ORTHOLOGS,
    PLAN_PREFIX,
    SETUP,
    Plan,
    PlanInputs,
    RunBound,
)
from veupathdb.testing.wire.idmap import IdMap
from veupathdb.testing.wire.key import FAKE_USER_ID
from veupathdb.testing.wire.models import Cassette
from veupathdb.testing.wire.redact import Identity
from veupathdb.testing.wire.refresh import (
    CassetteRun,
    UnsafeRequestError,
    WdkSession,
    deleted,
)
from veupathdb.testing.wire.store import WireStore

ORTHOLOG_PARAMETERS = ["gene_result", "organism", "isSyntenic"]

_EASTERN = ZoneInfo("America/New_York")
_OPENS = 21
_CLOSES = 6
_SATURDAY = 5
_SERVER_ERROR = 500
_REFUSED = range(400, 500)
_OK = 200
_ROLLING = timedelta(hours=24)
_LEFT = "fill-left.json"
_STRATEGY = "strategies/"


class BudgetStop(httpx.TransportError):
    pass


class BudgetBusyError(RuntimeError):
    pass


class FillRefusedError(ValueError):
    pass


class _DefinitionError(ValueError):
    pass


class Clock(Protocol):
    def now(self) -> datetime: ...

    async def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)


class Limits(BaseModel):
    model_config = ConfigDict(frozen=True)

    reserve: int
    cap: int = 10_000
    gap_seconds: float = 0.25
    failures: int = 3
    refusals: int = 5
    baseline: int = 50
    recent: int = 20
    slowdown: float = 3.0


class _Sent(BaseModel):
    model_config = ConfigDict(frozen=True)

    sent: list[datetime] = Field(default_factory=list)


class Budget:
    def __init__(self, path: Path, clock: Clock, limits: Limits) -> None:
        self.path = path
        self.clock = clock
        self.limits = limits
        self.stopped = ""
        self.bound = RunBound(total=limits.cap, sweeps=0, closing=0)
        self.sent = 0
        self._held = False
        self._closing = False
        self._past_setup = False
        self._broken = ""
        self._failures = 0
        self._refusals = 0
        self._latencies: list[float] = []
        self._last: datetime | None = None

    @contextmanager
    def hold(self) -> Iterator[None]:
        lock = self.path.with_name(f"{self.path.name}.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        with lock.open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                message = f"another fill holds {lock}"
                raise BudgetBusyError(message) from error
            self._held = True
            try:
                yield
            finally:
                self._held = False
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _recent(self) -> list[datetime]:
        if not self.path.is_file():
            return []
        since = self.clock.now() - _ROLLING
        held = _Sent.model_validate_json(self.path.read_text()).sent
        return [at for at in held if at > since]

    def count(self) -> int:
        return len(self._recent())

    def window_open(self) -> bool:
        local = self.clock.now().astimezone(_EASTERN)
        weekend = local.weekday() >= _SATURDAY
        return weekend or local.hour >= _OPENS or local.hour < _CLOSES

    def close_out(self) -> None:
        self._closing = True

    def past_setup(self) -> None:
        self._past_setup = True

    def _stop(self, reason: str) -> None:
        self.stopped = self.stopped or reason

    def _broke(self, error: OSError | ValidationError) -> BudgetStop:
        self._broken = f"the request counter failed: {error}"
        self._stop(self._broken)
        return BudgetStop(self._broken)

    def _held_back(self, method: str) -> int:
        if self._closing:
            return 0
        sweeps = 0 if method == "DELETE" else self.bound.sweeps
        return self.bound.closing + sweeps

    def _sweeping(self, method: str) -> bool:
        return method == "DELETE" or self._closing

    def _room(self, method: str) -> None:
        try:
            counted = self.count()
        except (OSError, ValidationError) as error:
            raise self._broke(error) from error
        room = self.limits.cap - (0 if self._sweeping(method) else self.limits.reserve)
        if counted >= room:
            self._stop(f"the cap of {self.limits.cap} requests in 24 hours is reached")
            raise BudgetStop(self.stopped)
        ceiling = self.bound.ceiling()
        if self.sent >= ceiling - self._held_back(method):
            self._stop(f"the run reached its ceiling of {ceiling} requests")
            raise BudgetStop(self.stopped)

    def _count_one(self, at: datetime) -> None:
        written = self.path.with_suffix(".tmp")
        try:
            sent = _Sent(sent=[*self._recent(), at])
            written.write_text(sent.model_dump_json())
            written.replace(self.path)
        except (OSError, ValidationError) as error:
            raise self._broke(error) from error
        self.sent += 1

    async def admit(self, method: str) -> None:
        if not self._held:
            message = "the budget lock is not held"
            raise BudgetStop(message)
        if self._broken:
            raise BudgetStop(self._broken)
        self._room(method)
        if not self.window_open():
            self._stop("the off-hours window closed")
        if self.stopped and not self._sweeping(method):
            raise BudgetStop(self.stopped)
        if self._last is not None:
            waited = (self.clock.now() - self._last).total_seconds()
            if waited < self.limits.gap_seconds:
                await self.clock.sleep(self.limits.gap_seconds - waited)
        self._last = self.clock.now()
        self._count_one(self._last)

    def record(self, method: str, status: int | None, seconds: float) -> None:
        failed = status is None or status >= _SERVER_ERROR
        self._failures = self._failures + 1 if failed else 0
        if self._failures >= self.limits.failures:
            self._stop(f"{self._failures} answers in a row were 5xx or timeouts")
        if self._past_setup and method != "DELETE" and status is not None:
            self._refusals = self._refusals + 1 if status in _REFUSED else 0
        if self._refusals >= self.limits.refusals:
            self._stop(f"{self._refusals} answers in a row were 4xx")
        self._latencies.append(seconds)
        if len(self._latencies) <= self.limits.baseline:
            return
        first = median(self._latencies[: self.limits.baseline])
        recent = median(self._latencies[-self.limits.recent :])
        if recent > self.limits.slowdown * first:
            self._stop(
                f"the median latency of the last {self.limits.recent} requests, "
                f"{1000 * recent:.0f} ms, is over {self.limits.slowdown:g}x "
                f"the first {self.limits.baseline} ({1000 * first:.0f} ms)"
            )


class BudgetTransport(httpx.AsyncBaseTransport):
    def __init__(self, budget: Budget, inner: httpx.AsyncBaseTransport) -> None:
        self.budget = budget
        self.inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        await self.budget.admit(request.method)
        started = self.budget.clock.now()
        try:
            response = await self.inner.handle_async_request(request)
            await response.aread()
        except httpx.HTTPError:
            self.budget.record(request.method, None, self._since(started))
            raise
        self.budget.record(request.method, response.status_code, self._since(started))
        return response

    def _since(self, started: datetime) -> float:
        return (self.budget.clock.now() - started).total_seconds()

    async def aclose(self) -> None:
        await self.inner.aclose()


class Account(BaseModel):
    model_config = ConfigDict(frozen=True)

    email: str
    password: SecretStr
    host: str


class FillResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    cassettes: int
    errors: list[str]
    stopped: str
    sent: int
    remaining: list[str] = Field(default_factory=list)
    unattached: list[str] = Field(default_factory=list)


class _Left(BaseModel):
    model_config = ConfigDict(frozen=True)

    remaining: list[str] = Field(default_factory=list)
    unattached: list[str] = Field(default_factory=list)


class _Parameter(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    vocabulary: WDKVocabulary | None = None


class _SearchData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    urlSegment: str = ""
    paramNames: list[str]
    parameters: list[_Parameter] = Field(default_factory=list)


class _Definition(BaseModel):
    model_config = ConfigDict(extra="ignore")

    searchData: _SearchData


class _Listed(BaseModel):
    model_config = ConfigDict(extra="ignore")

    strategyId: int
    name: str = ""


_LISTED: TypeAdapter[list[_Listed]] = TypeAdapter(list[_Listed])


def _definitions(out: WireStore, cassette: Cassette | None) -> list[_SearchData]:
    if cassette is None or not cassette.exchanges:
        message = "the setup definitions were not read"
        raise _DefinitionError(message)
    read: list[_SearchData] = []
    for exchange in cassette.exchanges:
        if exchange.status != _OK or exchange.response is None:
            message = f"{exchange.path} answered {exchange.status}"
            raise _DefinitionError(message)
        try:
            body = out.read_body(exchange.response)
            read.append(_Definition.model_validate_json(body).searchData)
        except ValidationError as error:
            message = f"{exchange.path} does not parse: {error}"
            raise _DefinitionError(message) from error
    return read


def _orthologs_problem(data: _SearchData, organisms: list[str]) -> str:
    if data.paramNames != ORTHOLOG_PARAMETERS:
        return f"{ORTHOLOGS} takes {data.paramNames}, not {ORTHOLOG_PARAMETERS}"
    terms = {
        option.value
        for parameter in data.parameters
        if parameter.name == "organism"
        for option in flatten_vocab(parameter.vocabulary)
    }
    missing = [organism for organism in organisms if organism not in terms]
    if missing:
        return f"the {ORTHOLOGS} organism vocabulary lacks {missing}"
    return ""


def _searches_problem(read: list[_SearchData], inputs: PlanInputs) -> str:
    found = {data.urlSegment: data.paramNames for data in read}
    planned = {s: names for s, names in inputs.searches.items() if s != ORTHOLOGS}
    if found != planned:
        return f"the site's search parameters {found} differ from the plan's {planned}"
    return ""


def _refuse(plan: Plan, budget: Budget, approved_sha: str) -> None:
    sha = plan.totals().sha256
    if sha != approved_sha:
        message = f"the plan hashes to {sha}, not the approved {approved_sha}"
        raise FillRefusedError(message)
    if not budget.window_open():
        message = "the fill runs only from 21:00 to 06:00 US Eastern or on a weekend"
        raise FillRefusedError(message)
    names = [c.header.cassette for c in plan.cassettes[:2]]
    if names != [SETUP, DEFINITIONS]:
        message = f"the plan does not start with {SETUP} and {DEFINITIONS}"
        raise FillRefusedError(message)
    if budget.limits.reserve < plan.sweep_reserve():
        message = (
            f"the budget keeps {budget.limits.reserve} requests for sweeps, "
            f"the plan needs {plan.sweep_reserve()}"
        )
        raise FillRefusedError(message)


class _Closing(BaseModel):
    model_config = ConfigDict(frozen=True)

    listed: bool
    errors: list[str] = Field(default_factory=list)
    remaining: list[str] = Field(default_factory=list)


class _Played:
    def __init__(
        self, run: CassetteRun, out: WireStore, session: WdkSession, budget: Budget
    ) -> None:
        self.run = run
        self.out = out
        self.session = session
        self.budget = budget
        self.cassettes = 0
        self.errors: list[str] = []

    async def one(self, cassette: Cassette) -> Cassette | None:
        result = await self.run.one(cassette)
        self.cassettes += result.cassette is not None
        self.errors.extend([result.error] if result.error else [])
        return result.cassette

    async def finished(self, inputs: PlanInputs, problem: str) -> FillResult:
        identity = self.run.identity
        closing = await _closed(self.session, self.budget, inputs, identity)
        unswept = [_on_account(path) for path in self.run.unswept]
        strategies = [p for p in unswept if p.startswith(_STRATEGY)]
        left = _Left(
            remaining=list(
                dict.fromkeys(
                    [
                        *(closing.remaining if closing.listed else strategies),
                        *(p for p in unswept if not p.startswith(_STRATEGY)),
                    ]
                )
            ),
            unattached=self.run.unattached,
        )
        _record(self.out, left)
        return FillResult(
            cassettes=self.cassettes,
            errors=[_fake(e, identity) for e in [*self.errors, *closing.errors]],
            stopped=_fake(self.budget.stopped or problem, identity),
            sent=self.budget.sent,
            remaining=left.remaining,
            unattached=left.unattached,
        )


async def _checked_setup(plan: Plan, played: _Played) -> str:
    setup, definitions, *_ = plan.cassettes
    try:
        orthologs = _definitions(played.out, await played.one(setup))
        problem = _orthologs_problem(orthologs[0], plan.inputs.organisms)
        if problem:
            return problem
        searches = _definitions(played.out, await played.one(definitions))
    except _DefinitionError as error:
        return str(error)
    return _searches_problem(searches, plan.inputs)


async def _replayed(plan: Plan, played: _Played) -> str:
    problem = await _checked_setup(plan, played)
    if problem:
        return problem
    played.budget.past_setup()
    for cassette in plan.cassettes[2:]:
        if played.budget.stopped:
            return ""
        await played.one(cassette)
    if not played.budget.stopped:
        try:
            await played.session.read_builds()
        except httpx.HTTPError as error:
            played.errors.append(f"the final build read failed: {error}")
    return ""


async def _closed(
    session: WdkSession, budget: Budget, inputs: PlanInputs, identity: Identity
) -> _Closing:
    budget.close_out()
    path = f"{inputs.service}/users/{identity.user_id}/strategies"
    try:
        listed = await session.read(inputs.host, path)
    except (httpx.HTTPError, UnsafeRequestError) as error:
        message = f"the account's strategies could not be read: {error}"
        return _Closing(listed=False, errors=[message])
    try:
        strategies = _LISTED.validate_json(listed.content)
    except ValidationError:
        message = (
            f"the account's strategies answer ({listed.status_code}) does not parse"
        )
        return _Closing(listed=False, errors=[message])
    remaining: list[str] = []
    for strategy in strategies:
        if not strategy.name.startswith(PLAN_PREFIX):
            continue
        try:
            status = await session.sweep(inputs.host, f"{path}/{strategy.strategyId}")
        except httpx.HTTPError, UnsafeRequestError:
            status = 0
        if not deleted(status):
            remaining.append(f"{_STRATEGY}{strategy.strategyId}")
    return _Closing(listed=True, remaining=remaining)


def _on_account(path: str) -> str:
    return "/".join(path.rsplit("/", 2)[-2:])


def _fake(text: str, identity: Identity) -> str:
    return re.sub(rf"(?<!\d){identity.user_id}(?!\d)", str(FAKE_USER_ID), text)


def _record(out: WireStore, left: _Left) -> None:
    out.root.mkdir(parents=True, exist_ok=True)
    out.write_manifest()
    (out.root / _LEFT).write_text(left.model_dump_json(indent=2) + "\n")


def _interrupted(result: FillResult) -> str:
    remaining = ", ".join(result.remaining) or "nothing"
    unattached = ", ".join(result.unattached) or "none"
    return (
        f"the fill was interrupted; left on the account: {remaining}; "
        f"possible unattached steps: {unattached}\n"
    )


def _not_signed_in(out: WireStore, budget: Budget, stopped: str) -> FillResult:
    _record(out, _Left())
    return FillResult(
        cassettes=0, errors=[], stopped=budget.stopped or stopped, sent=budget.sent
    )


async def _run(
    plan: Plan, out: WireStore, session: WdkSession, budget: Budget, account: Account
) -> FillResult:
    password = account.password.get_secret_value()
    try:
        identity = await session.sign_in(account.email, password, account.host)
        await session.read_builds()
    except (httpx.HTTPError, PermissionError) as error:
        return _not_signed_in(out, budget, f"the sign-in did not finish: {error}")
    except ValidationError:
        stopped = "the sign-in answered a current user that does not parse"
        return _not_signed_in(out, budget, stopped)
    run = CassetteRun(
        plan.read_body, out, session, identity, IdMap.sweep_paths_outside_strategies
    )
    played = _Played(run, out, session, budget)
    try:
        problem = await _replayed(plan, played)
    except BaseException:
        sys.stderr.write(_interrupted(await played.finished(plan.inputs, "")))
        raise
    return await played.finished(plan.inputs, problem)


async def fill(
    plan: Plan,
    out: WireStore,
    session: WdkSession,
    budget: Budget,
    approved_sha: str,
    account: Account,
) -> FillResult:
    _refuse(plan, budget, approved_sha)
    budget.bound = plan.run_bound()
    try:
        with budget.hold():
            return await _run(plan, out, session, budget, account)
    except BudgetBusyError as error:
        raise FillRefusedError(str(error)) from error
