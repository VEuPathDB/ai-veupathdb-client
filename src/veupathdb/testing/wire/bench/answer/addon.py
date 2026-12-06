from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections import Counter
from dataclasses import dataclass
from typing import ClassVar, Literal
from urllib.parse import urlsplit

from mitmproxy import http
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from veupathdb.json_types import JSONObject
from veupathdb.settings import DEFAULT_OAUTH_URL
from veupathdb.testing.wire.addon import (
    cassette_email,
    current_user,
    is_current_user,
    json_response,
    recorded_response,
    request_query,
    request_token,
)
from veupathdb.testing.wire.bench.answer import computed, state
from veupathdb.testing.wire.bench.answer.admission import admitted
from veupathdb.testing.wire.bench.answer.model import (
    Answered,
    AnswerRequest,
    CaseState,
    FamilyName,
    Miss,
)
from veupathdb.testing.wire.bench.answer.route import FAMILIES, family_of
from veupathdb.testing.wire.bench.clock import Clock, SystemClock
from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.models import Exchange
from veupathdb.testing.wire.signing import SigningKey, TokenClaims, token_claims

logger = logging.getLogger(__name__)

CONTROL = "/__bench/"
_HALTED = "halted"
_OUTSIDE = "host outside the snapshot"
SLOW_COUNT_SECONDS = 10.0
_OVER_THE_THRESHOLD = 0.5


class BenchMiss(BaseModel):
    model_config = ConfigDict(frozen=True)

    case: str | None
    method: str
    host: str
    path: str
    shape: str
    family: FamilyName | None
    reason: str


class _Begin(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: str
    seed: list[Exchange] = Field(default_factory=list)


class _End(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case: str


class _Case:
    def __init__(self, case: str) -> None:
        self.state = CaseState(case)
        self.misses: list[BenchMiss] = []
        self.halted = 0
        self.answered: Counter[FamilyName] = Counter()

    def report(self) -> JSONObject:
        return {
            "case": self.state.case,
            "misses": [miss.model_dump(mode="json") for miss in self.misses],
            "halted": self.halted,
            "answered": dict(sorted(self.answered.items())),
        }


def _request(request: http.Request) -> AnswerRequest:
    return AnswerRequest(
        host=request.pretty_host,
        method=request.method,
        path=urlsplit(request.path).path,
        query=tuple(request_query(request)),
        body=request.content or b"",
    )


def _refusal(miss: BenchMiss) -> http.Response:
    logger.warning(
        "bench miss (%s): %s %s %s: %s",
        miss.case,
        miss.method,
        miss.host,
        miss.path,
        miss.reason,
    )
    return json_response(
        418,
        {"benchMiss": True, **miss.model_dump(mode="json")},
        {"X-Bench-Miss": "1"},
    )


def _shape_name(request: http.Request) -> str:
    shape = shape_of(request.method, urlsplit(request.path).path)
    return f"{shape.method} {shape.template}"


def _control_body[T: BaseModel](
    kind: type[T], request: http.Request
) -> T | http.Response:
    try:
        return kind.model_validate_json(request.content or b"{}")
    except ValidationError as error:
        first = error.errors(include_url=False)[0]
        return json_response(
            400,
            {
                "error": "a control body the bench cannot read:"
                f" {first['loc']} {first['msg']}"
            },
        )


@dataclass(frozen=True)
class Responded:
    response: http.Response
    wait_seconds: float = 0.0


def _answered(answered: Answered, slow_count_seconds: float) -> Responded:
    slow = answered.latency_ms >= slow_count_seconds * 1000
    return Responded(
        recorded_response(
            answered.status,
            answered.body,
            answered.content_type,
            answered.set_cookies,
        ),
        slow_count_seconds + _OVER_THE_THRESHOLD if slow else 0.0,
    )


class _Answering(ABC):
    halts: ClassVar[bool]

    @property
    @abstractmethod
    def mode(self) -> Literal["answer", "judge"]: ...

    def __init__(
        self,
        snapshot: Snapshot,
        hosts: frozenset[str],
        *,
        oauth_url: str = DEFAULT_OAUTH_URL,
        slow_count_seconds: float = SLOW_COUNT_SECONDS,
        clock: Clock | None = None,
    ) -> None:
        self.snapshot = snapshot
        self.slow_count_seconds = slow_count_seconds
        self.clock = clock or SystemClock()
        self._waits: dict[str, float] = {}
        self.hosts = hosts
        self.oauth_host = urlsplit(oauth_url).hostname or ""
        self.key = SigningKey.generate()
        self._cases: dict[str, _Case] = {}
        self._caseless: list[BenchMiss] = []
        self._tokenless: Counter[FamilyName] = Counter()

    def request(self, flow: http.HTTPFlow) -> None:
        try:
            responded = self.respond(flow.request)
        except Exception as error:
            logger.exception("bench proxy error on %s", flow.request.path)
            responded = self._proxy_error(flow.request, error)
        flow.response = responded.response
        if responded.wait_seconds:
            self._waits[flow.id] = responded.wait_seconds

    async def response(self, flow: http.HTTPFlow) -> None:
        wait = self._waits.pop(flow.id, 0.0)
        if wait:
            await self.clock.sleep(wait)

    def _proxy_error(self, request: http.Request, error: Exception) -> Responded:
        reason = f"proxy error: {type(error).__name__}"
        token = request_token(request)
        claims = token_claims(token) if token else None
        named = None if claims is None else claims.bench_case
        case = None if named is None else self._cases.get(named)
        miss = BenchMiss(
            case=named,
            method=request.method,
            host=request.pretty_host,
            path=urlsplit(request.path).path,
            shape=_shape_name(request),
            family=None,
            reason=reason,
        )
        if case is not None:
            return self._halt(case, miss)
        self._caseless.append(miss)
        self._halt_open(miss, reason)
        return Responded(_refusal(miss))

    def respond(self, request: http.Request) -> Responded:
        allowed = request.pretty_host in self.hosts | {self.oauth_host}
        if request.path.startswith(CONTROL) and not allowed:
            return Responded(self._control(request))
        if not allowed:
            return self._caseless_miss(_request(request), None, None, "host")
        return self._answer(request)

    def _control(self, request: http.Request) -> http.Response:
        route = (request.method, urlsplit(request.path).path)
        match route:
            case ("GET", "/__bench/health"):
                return json_response(
                    200,
                    {
                        "mode": self.mode,
                        "snapshot": self.snapshot.manifest.sha,
                        "tokenless": dict(sorted(self._tokenless.items())),
                        "caseless": [
                            miss.model_dump(mode="json") for miss in self._caseless
                        ],
                    },
                )
            case ("GET", "/__bench/signing-key"):
                return json_response(200, self.key.private_jwk())
            case ("POST", "/__bench/begin"):
                begin = _control_body(_Begin, request)
                return begin if isinstance(begin, http.Response) else self._begin(begin)
            case ("POST", "/__bench/end"):
                end = _control_body(_End, request)
                return end if isinstance(end, http.Response) else self._end(end)
            case _:
                return json_response(
                    404, {"error": f"no bench route {route[0]} {route[1]}"}
                )

    def _begin(self, begin: _Begin) -> http.Response:
        case = self._cases[begin.case] = _Case(begin.case)
        for exchange in begin.seed:
            miss = state.apply_seed(exchange, case.state, self.snapshot)
            if miss is not None:
                seeded = AnswerRequest(
                    host=exchange.host,
                    method=exchange.method,
                    path=exchange.path,
                    query=tuple(exchange.query),
                    body=exchange.request_bytes(),
                )
                halt = self._miss(seeded, begin.case, family_of(seeded), miss.reason)
                case.misses.append(halt)
                return json_response(
                    200, {"case": begin.case, "miss": halt.model_dump(mode="json")}
                )
        return json_response(200, {"case": begin.case})

    def _end(self, end: _End) -> http.Response:
        case = self._cases.pop(end.case, None)
        if case is None:
            return json_response(404, {"error": f"no bench case {end.case}"})
        return json_response(200, case.report())

    @staticmethod
    def _miss(
        request: AnswerRequest,
        case: str | None,
        family: FamilyName | None,
        reason: str,
    ) -> BenchMiss:
        shape = request.shape()
        return BenchMiss(
            case=case,
            method=request.method,
            host=request.host,
            path=request.path,
            shape=f"{shape.method} {shape.template}",
            family=family,
            reason=reason,
        )

    def _caseless_miss(
        self,
        request: AnswerRequest,
        case: str | None,
        family: FamilyName | None,
        reason: str,
    ) -> Responded:
        miss = self._miss(request, case, family, reason)
        self._caseless.append(miss)
        if case is None:
            self._halt_open(miss, reason)
        return Responded(_refusal(miss))

    def _halt_open(self, miss: BenchMiss, reason: str) -> None:
        unattributed = f"unattributed: {reason}"
        for open_case in self._cases.values():
            open_case.misses.append(
                miss.model_copy(
                    update={"case": open_case.state.case, "reason": unattributed}
                )
            )

    def _answer(self, flow_request: http.Request) -> Responded:
        request = _request(flow_request)
        if request.host == self.oauth_host and request.path.endswith("/jwks"):
            return Responded(json_response(200, self.key.jwks()))
        token = request_token(flow_request)
        claims = token_claims(token) if token else None
        if claims is None or claims.unclaimed():
            return self._without_case(request)
        return self._claimed(request, claims)

    def _claimed(self, request: AnswerRequest, claims: TokenClaims) -> Responded:
        refusal = claims.refusal()
        if refusal is not None:
            return self._caseless_miss(request, None, None, refusal)
        if claims.bench_case is None:
            return self._caseless_miss(request, None, None, "no case claim")
        case = self._cases.get(claims.bench_case)
        if case is None:
            return self._caseless_miss(
                request, claims.bench_case, None, "case not begun"
            )
        return self._in_case(request, case)

    def _without_case(self, request: AnswerRequest) -> Responded:
        if request.host != self.snapshot.manifest.host:
            return self._caseless_miss(request, None, None, _OUTSIDE)
        family = family_of(request)
        if family != "keyed":
            return self._caseless_miss(
                request, None, family, "outside the keyed family without a case"
            )
        refused = admitted(request, family)
        if refused is not None:
            return self._caseless_miss(request, None, family, refused.reason)
        answered = FAMILIES["keyed"](request, CaseState(""), self.snapshot)
        if isinstance(answered, Miss):
            return self._caseless_miss(request, None, family, answered.reason)
        self._tokenless["keyed"] += 1
        return _answered(answered, self.slow_count_seconds)

    def _in_case(self, request: AnswerRequest, case: _Case) -> Responded:
        name = case.state.case
        family = family_of(request)
        if case.misses and self.halts:
            case.halted += 1
            return Responded(_refusal(self._miss(request, name, family, _HALTED)))
        if request.host != self.snapshot.manifest.host:
            return self._halt(case, self._miss(request, name, None, _OUTSIDE))
        if is_current_user(request.method, request.path):
            return Responded(json_response(200, current_user(cassette_email(name))))
        if family is None:
            return self._halt(case, self._miss(request, name, None, "unknown shape"))
        answered = admitted(request, family) or FAMILIES[family](
            request, case.state, self.snapshot
        )
        if isinstance(answered, Miss):
            return self._halt(case, self._miss(request, name, family, answered.reason))
        case.answered[family] += 1
        return _answered(answered, self.slow_count_seconds)

    @staticmethod
    def _halt(case: _Case, miss: BenchMiss) -> Responded:
        case.misses.append(miss)
        return Responded(_refusal(miss))


class AnswerAddon(_Answering):
    halts = True

    @property
    def mode(self) -> Literal["answer"]:
        return "answer"


class JudgingAddon(_Answering):
    halts = False

    @property
    def mode(self) -> Literal["judge"]:
        return "judge"

    def feed(self, case: str, request: AnswerRequest) -> None:
        computed.fed(request, self._cases[case].state)
