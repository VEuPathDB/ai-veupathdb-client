from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import jwt
from pydantic import BaseModel, ConfigDict, SecretStr
from tests.unit.wire.bench._plans import CATALOG, RECORDED
from tests.unit.wire.bench._wire import PLASMO, SERVICE

from veupathdb.testing.wire import WireStore
from veupathdb.testing.wire.bench.fill import (
    Account,
    Budget,
    BudgetTransport,
    FillResult,
    Limits,
    fill,
)
from veupathdb.testing.wire.bench.fill_plan import ORGANISMS, pilot_plan
from veupathdb.testing.wire.bench.plan import Plan, load_plan
from veupathdb.testing.wire.refresh import WdkSession

REAL_ID = 31337
EMAIL = "acct@example.org"
REGISTERED = jwt.encode(
    {"sub": "1", "is_guest": False, "exp": 4102444800}, "k" * 32, algorithm="HS256"
)
NIGHT = datetime(2026, 12, 8, 8, 0, tzinfo=UTC)
NOON = datetime(2026, 12, 8, 17, 0, tzinfo=UTC)
SATURDAY_NOON = datetime(2026, 12, 12, 17, 0, tzinfo=UTC)
REAL_USER = f"{SERVICE}/users/{REAL_ID}"
SEARCHES = f"{SERVICE}/record-types/transcript/searches"
ACCOUNT = Account(email=EMAIL, password=SecretStr("pw"), host=PLASMO)

Failure = Callable[[httpx.Request], httpx.Response | None]
Lost = Callable[[httpx.Request], bool]


class FakeClock:
    def __init__(self, at: datetime) -> None:
        self.at = at
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self.at

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.at += timedelta(seconds=seconds)


def _vocabulary(organisms: list[str]) -> dict[str, object]:
    return {
        "data": {"display": "@@fake@@", "term": "@@fake@@"},
        "children": [
            {"data": {"display": o, "term": o}, "children": []} for o in organisms
        ],
    }


def definition(search: str, names: list[str], organisms: list[str]) -> object:
    parameters = [
        {"name": "organism", "vocabulary": _vocabulary(organisms)}
        if name == "organism"
        else {"name": name}
        for name in names
    ]
    return {
        "searchData": {
            "urlSegment": search,
            "paramNames": names,
            "parameters": parameters,
        }
    }


class _Named(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = ""


class Upstream:
    def __init__(
        self,
        clock: FakeClock,
        fail: Failure | None = None,
        lost: Lost | None = None,
        latency: Callable[[int], float] | None = None,
    ) -> None:
        self.clock = clock
        self.fail = fail
        self.lost = lost
        self.latency = latency
        self.organisms = list(ORGANISMS)
        self.searches = dict(CATALOG.parameters)
        self.next_id = 5000
        self.sent: list[str] = []
        self.at: list[datetime] = []
        self.strategies: list[str] = []
        self.live: dict[str, str] = {}
        self.deleted: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.sent.append(f"{request.method} {request.url.path}")
        self.at.append(self.clock.now())
        if self.latency is not None:
            self.clock.at += timedelta(seconds=self.latency(len(self.sent)))
        failed = self.fail(request) if self.fail is not None else None
        if failed is not None:
            return failed
        answer = self._answer(request, request.url.path)
        if self.lost is not None and self.lost(request):
            message = "the answer was lost"
            raise httpx.ReadTimeout(message, request=request)
        return answer

    def _answer(self, request: httpx.Request, path: str) -> httpx.Response:
        fixed = {
            f"{SERVICE}/login": httpx.Response(
                204, headers={"set-cookie": f"Authorization={REGISTERED}; Path=/"}
            ),
            f"{SERVICE}/users/current": httpx.Response(
                200, json={"id": REAL_ID, "email": EMAIL, "isGuest": False}
            ),
            SERVICE: httpx.Response(200, json={"buildNumber": 70}),
        }
        search = path.removeprefix(f"{SEARCHES}/")
        if request.method == "GET" and search in self.searches:
            body = definition(search, self.searches[search], self.organisms)
            return httpx.Response(200, json=body)
        return fixed.get(path) or self._user(request, path)

    def _user(self, request: httpx.Request, path: str) -> httpx.Response:
        if request.method == "POST" and path == f"{REAL_USER}/steps":
            self.next_id += 1
            return httpx.Response(200, json={"id": self.next_id})
        if request.method == "POST" and path == f"{REAL_USER}/strategies":
            self.next_id += 1
            made = str(self.next_id)
            self.strategies.append(made)
            self.live[made] = _Named.model_validate_json(request.content).name
            return httpx.Response(200, json={"id": self.next_id})
        if request.method == "GET" and path == f"{REAL_USER}/strategies":
            listed = [{"strategyId": int(s), "name": n} for s, n in self.live.items()]
            return httpx.Response(200, json=listed)
        if request.method == "DELETE":
            gone = path.removeprefix(f"{REAL_USER}/")
            self.deleted.append(gone)
            self.live.pop(gone.removeprefix("strategies/"), None)
            return httpx.Response(204)
        return httpx.Response(200, json={"meta": {"totalCount": 0}, "records": []})


def budget_at(tmp_path: Path, clock: FakeClock, limits: Limits | None = None) -> Budget:
    return Budget(tmp_path / "counter.json", clock, limits or Limits(reserve=40))


def session_on(upstream: Upstream, budget: Budget) -> WdkSession:
    transport = BudgetTransport(budget, httpx.MockTransport(upstream))
    return WdkSession(
        {PLASMO: f"https://{PLASMO}{SERVICE}"}, httpx.AsyncClient(transport=transport)
    )


def pilot(root: Path) -> Plan:
    return load_plan(pilot_plan(root, 1, RECORDED, CATALOG))


async def run_fill(
    tmp_path: Path, upstream: Upstream, budget: Budget, plan: Plan | None = None
) -> FillResult:
    plan = plan or pilot(tmp_path / "plan")
    return await fill(
        plan,
        WireStore(tmp_path / "out"),
        session_on(upstream, budget),
        budget,
        plan.totals().sha256,
        ACCOUNT,
    )


def swept_every_strategy(upstream: Upstream) -> bool:
    deleted = sorted(d for d in upstream.deleted if d.startswith("strategies/"))
    return upstream.live == {} and deleted == sorted(
        f"strategies/{s}" for s in upstream.strategies
    )


def strategy_named(text: str) -> Callable[[httpx.Request], bool]:
    def named(request: httpx.Request) -> bool:
        return (
            request.method == "POST"
            and request.url.path == f"{REAL_USER}/strategies"
            and text in _Named.model_validate_json(request.content).name
        )

    return named
