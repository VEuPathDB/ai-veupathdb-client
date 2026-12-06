from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Protocol
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from veupathdb.domain.parameters.wdk_vocab import WDKVocabulary, flatten_vocab
from veupathdb.testing.wire.bench.fill_plan import (
    ORTHOLOGS,
    SETUP,
    dry_run,
    plan_cassettes,
    read_inputs,
)
from veupathdb.testing.wire.idmap import IdMap
from veupathdb.testing.wire.models import Cassette
from veupathdb.testing.wire.refresh import CassetteRun, WdkSession
from veupathdb.testing.wire.store import WireStore

ORTHOLOG_PARAMETERS = ["gene_result", "organism", "isSyntenic"]

_EASTERN = ZoneInfo("America/New_York")
_OPENS = 21
_CLOSES = 6
_SATURDAY = 5
_SERVER_ERROR = 500
_OK = 200


class BudgetStop(httpx.TransportError):
    pass


class FillRefusedError(ValueError):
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

    cap: int = 10_000
    reserve: int = 10
    gap_seconds: float = 0.25
    failures: int = 3
    baseline: int = 50
    slowdown: float = 3.0


class _Counts(BaseModel):
    model_config = ConfigDict(frozen=True)

    days: dict[str, int] = Field(default_factory=dict)


class Budget:
    def __init__(self, path: Path, clock: Clock, limits: Limits) -> None:
        self.path = path
        self.clock = clock
        self.limits = limits
        self.stopped = ""
        self._failures = 0
        self._latencies: list[float] = []
        self._last: datetime | None = None

    def _day(self) -> str:
        return self.clock.now().astimezone(_EASTERN).date().isoformat()

    def _read(self) -> _Counts:
        if not self.path.is_file():
            return _Counts()
        return _Counts.model_validate_json(self.path.read_text())

    def count(self) -> int:
        return self._read().days.get(self._day(), 0)

    def window_open(self) -> bool:
        local = self.clock.now().astimezone(_EASTERN)
        weekend = local.weekday() >= _SATURDAY
        return weekend or local.hour >= _OPENS or local.hour < _CLOSES

    def _stop(self, reason: str) -> None:
        self.stopped = self.stopped or reason

    async def admit(self, method: str) -> None:
        sweeping = method == "DELETE"
        room = self.limits.cap - (0 if sweeping else self.limits.reserve)
        if self.count() >= room:
            self._stop(f"the day cap of {self.limits.cap} requests is reached")
            raise BudgetStop(self.stopped)
        if not self.window_open():
            self._stop("the off-hours window closed")
        if self.stopped and not sweeping:
            raise BudgetStop(self.stopped)
        if self._last is not None:
            waited = (self.clock.now() - self._last).total_seconds()
            if waited < self.limits.gap_seconds:
                await self.clock.sleep(self.limits.gap_seconds - waited)
        self._last = self.clock.now()

    def record(self, status: int | None, seconds: float) -> None:
        counts = self._read()
        day = self._day()
        days = {**counts.days, day: counts.days.get(day, 0) + 1}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        written = self.path.with_suffix(".tmp")
        written.write_text(_Counts(days=days).model_dump_json())
        written.replace(self.path)
        failed = status is None or status >= _SERVER_ERROR
        self._failures = self._failures + 1 if failed else 0
        if self._failures >= self.limits.failures:
            self._stop(f"{self._failures} answers in a row were 5xx or timeouts")
        self._latencies.append(seconds)
        self._check_latency()

    def _check_latency(self) -> None:
        window = self.limits.baseline
        if len(self._latencies) <= window:
            return
        first = median(self._latencies[:window])
        recent = median(self._latencies[-window:])
        if recent > self.limits.slowdown * first:
            self._stop(
                f"the median latency of the last {window} requests, "
                f"{1000 * recent:.0f} ms, is over {self.limits.slowdown:g}x "
                f"the first {window} ({1000 * first:.0f} ms)"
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
        except httpx.TransportError:
            self.budget.record(None, self._since(started))
            raise
        self.budget.record(response.status_code, self._since(started))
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


class _Parameter(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    vocabulary: WDKVocabulary | None = None


class _SearchData(BaseModel):
    model_config = ConfigDict(extra="ignore")

    paramNames: list[str]
    parameters: list[_Parameter]


class _Definition(BaseModel):
    model_config = ConfigDict(extra="ignore")

    searchData: _SearchData


def _definition_problem(
    out: WireStore, cassette: Cassette | None, organisms: list[str]
) -> str:
    read = cassette.exchanges[0] if cassette is not None else None
    if read is None or read.status != _OK or read.response is None:
        return f"the {ORTHOLOGS} definition was not read"
    try:
        definition = _Definition.model_validate_json(out.read_body(read.response))
    except ValidationError as error:
        return f"the {ORTHOLOGS} definition does not parse: {error}"
    data = definition.searchData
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


def _refuse(plan: WireStore, budget: Budget, approved_sha: str) -> list[Cassette]:
    sha = dry_run(plan).sha256
    if sha != approved_sha:
        message = f"the plan hashes to {sha}, not the approved {approved_sha}"
        raise FillRefusedError(message)
    if not budget.window_open():
        message = "the fill runs only from 21:00 to 06:00 US Eastern or on a weekend"
        raise FillRefusedError(message)
    cassettes = plan_cassettes(plan)
    if not cassettes or cassettes[0].header.cassette != SETUP:
        message = f"the plan does not start with {SETUP}"
        raise FillRefusedError(message)
    return cassettes


async def fill(
    plan: WireStore,
    out: WireStore,
    session: WdkSession,
    budget: Budget,
    approved_sha: str,
    account: Account,
) -> FillResult:
    setup, *rest = _refuse(plan, budget, approved_sha)
    password = account.password.get_secret_value()
    identity = await session.sign_in(account.email, password, account.host)
    await session.read_builds()
    run = CassetteRun(
        plan, session, identity, out, IdMap.sweep_paths_outside_strategies
    )
    first = await run.one(setup)
    problem = first.error or _definition_problem(
        out, first.cassette, read_inputs(plan).organisms
    )
    written = [first.cassette] if first.cassette is not None else []
    errors = [problem] if problem else []
    for cassette in [] if problem else rest:
        if budget.stopped:
            break
        result = await run.one(cassette)
        written.extend([result.cassette] if result.cassette is not None else [])
        errors.extend([result.error] if result.error else [])
    if not problem and not budget.stopped:
        with contextlib.suppress(BudgetStop):
            await session.read_builds()
    out.write_manifest()
    return FillResult(
        cassettes=len(written), errors=errors, stopped=budget.stopped or problem
    )
