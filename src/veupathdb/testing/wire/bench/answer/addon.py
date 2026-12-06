from __future__ import annotations

import logging
from collections import Counter
from typing import Literal
from urllib.parse import urlsplit

from mitmproxy import http
from pydantic import BaseModel, ConfigDict, Field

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
from veupathdb.testing.wire.bench.answer import state
from veupathdb.testing.wire.bench.answer.model import (
    Answered,
    AnswerRequest,
    CaseState,
    FamilyName,
    Miss,
)
from veupathdb.testing.wire.bench.answer.route import FAMILIES, family_of
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.models import Exchange
from veupathdb.testing.wire.signing import SigningKey, TokenClaims, token_claims

logger = logging.getLogger(__name__)

CONTROL = "/__bench/"
_HALTED = "halted"
_OUTSIDE = "host outside the snapshot"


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


def _answered(answered: Answered) -> http.Response:
    return recorded_response(
        answered.status, answered.body, answered.content_type, answered.set_cookies
    )


class AnswerAddon:
    mode: Literal["answer"] = "answer"

    def __init__(
        self,
        snapshot: Snapshot,
        hosts: frozenset[str],
        *,
        oauth_url: str = DEFAULT_OAUTH_URL,
    ) -> None:
        self.snapshot = snapshot
        self.hosts = hosts
        self.oauth_host = urlsplit(oauth_url).hostname or ""
        self.key = SigningKey.generate()
        self._cases: dict[str, _Case] = {}
        self._caseless: list[BenchMiss] = []

    def request(self, flow: http.HTTPFlow) -> None:
        request = flow.request
        allowed = request.pretty_host in self.hosts | {self.oauth_host}
        if request.path.startswith(CONTROL) and not allowed:
            flow.response = self._control(request)
            return
        if not allowed:
            flow.response = self._caseless_miss(_request(request), None, None, "host")
            return
        flow.response = self._answer(request)

    def _control(self, request: http.Request) -> http.Response:
        route = (request.method, urlsplit(request.path).path)
        match route:
            case ("GET", "/__bench/health"):
                return json_response(
                    200,
                    {
                        "mode": self.mode,
                        "snapshot": self.snapshot.manifest.sha,
                        "caseless": [
                            miss.model_dump(mode="json") for miss in self._caseless
                        ],
                    },
                )
            case ("GET", "/__bench/signing-key"):
                return json_response(200, self.key.private_jwk())
            case ("POST", "/__bench/begin"):
                return self._begin(_Begin.model_validate_json(request.content or b"{}"))
            case ("POST", "/__bench/end"):
                return self._end(_End.model_validate_json(request.content or b"{}"))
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
    ) -> http.Response:
        miss = self._miss(request, case, family, reason)
        self._caseless.append(miss)
        if case is None:
            unattributed = f"unattributed: {reason}"
            for open_case in self._cases.values():
                open_case.misses.append(
                    miss.model_copy(
                        update={"case": open_case.state.case, "reason": unattributed}
                    )
                )
        return _refusal(miss)

    def _answer(self, flow_request: http.Request) -> http.Response:
        request = _request(flow_request)
        if request.host == self.oauth_host and request.path.endswith("/jwks"):
            return json_response(200, self.key.jwks())
        token = request_token(flow_request)
        claims = token_claims(token) if token else None
        if claims is None or (claims.is_guest and claims.bench_case is None):
            return self._without_case(request)
        return self._claimed(request, claims)

    def _claimed(self, request: AnswerRequest, claims: TokenClaims) -> http.Response:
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

    def _without_case(self, request: AnswerRequest) -> http.Response:
        if request.host != self.snapshot.manifest.host:
            return self._caseless_miss(request, None, None, _OUTSIDE)
        family = family_of(request)
        if family != "keyed":
            return self._caseless_miss(
                request, None, family, "outside the keyed family without a case"
            )
        answered = FAMILIES["keyed"](request, CaseState(""), self.snapshot)
        if isinstance(answered, Miss):
            return self._caseless_miss(request, None, family, answered.reason)
        return _answered(answered)

    def _in_case(self, request: AnswerRequest, case: _Case) -> http.Response:
        name = case.state.case
        family = family_of(request)
        if case.misses:
            case.halted += 1
            return _refusal(self._miss(request, name, family, _HALTED))
        if request.host != self.snapshot.manifest.host:
            return self._halt(case, self._miss(request, name, None, _OUTSIDE))
        if is_current_user(request.method, request.path):
            return json_response(200, current_user(cassette_email(name)))
        if family is None:
            return self._halt(case, self._miss(request, name, None, "unknown shape"))
        answered = FAMILIES[family](request, case.state, self.snapshot)
        if isinstance(answered, Miss):
            return self._halt(case, self._miss(request, name, family, answered.reason))
        case.answered[family] += 1
        return _answered(answered)

    @staticmethod
    def _halt(case: _Case, miss: BenchMiss) -> http.Response:
        case.misses.append(miss)
        return _refusal(miss)
