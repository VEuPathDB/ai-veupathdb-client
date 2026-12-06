from __future__ import annotations

import json
from collections import Counter
from urllib.parse import urlencode

from mitmproxy import http
from pydantic import BaseModel, Field

from veupathdb.json_types import JSONObject, JSONValue
from veupathdb.testing.wire.addon import is_current_user
from veupathdb.testing.wire.bench.answer.addon import AnswerAddon, BenchMiss
from veupathdb.testing.wire.bench.answer.model import AnswerRequest
from veupathdb.testing.wire.bench.answer.route import family_of
from veupathdb.testing.wire.bench.shapes import field_shape
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.idmap import DATASETS, IdMap
from veupathdb.testing.wire.key import FAKE_USER_ID
from veupathdb.testing.wire.models import STEPS, STRATEGIES, Cassette, Exchange
from veupathdb.testing.wire.signing import CASE_CLAIM
from veupathdb.testing.wire.store import WireStore

_IDENTITY = "identity"
_KEYED = "keyed"
_UNROUTED = "none"
_LIST = "GET /users/{u}/strategies"
_NEVER_COMPARED = "cachePreviouslyExisted"
_META = "meta"
_FOREVER = 4102444800
_MISS_STATUS = 418
_OK = 200
_MISS_HEADER = "X-Bench-Miss"
_HALTED = "halted"
_ACCOUNT_COPIED = frozenset(
    {
        "createdTime",
        "lastModified",
        "lastRunTime",
        "lastViewed",
        "signature",
        "author",
        "organization",
    }
)
_STEP_KEYS = frozenset({"id", "stepId", "rootStepId"})
_STRATEGY_KEY = "strategyId"
_STEPS_KEY = "steps"
_PARAMETERS_KEY = "parameters"
_STEP_INPUTS = ("bq_left_op_", "bq_right_op_", "gene_result")
_REASONS = 8


class FamilyTally(BaseModel):
    family: str
    sent: int = 0
    equal: int = 0
    superseded: int = 0
    differs: int = 0
    miss: int = 0
    halted: int = 0
    slow: int = 0
    first_difference: str | None = None
    first_miss: str | None = None
    reasons: Counter[str] = Field(default_factory=Counter)

    def line(self) -> str:
        return (
            f"{self.family}: sent {self.sent}, equal {self.equal},"
            f" superseded {self.superseded}, differs {self.differs}, miss {self.miss}, halted {self.halted},"
            f" slow {self.slow}"
        )

    def lines(self) -> list[str]:
        shown = [self.line()]
        if self.first_difference is not None:
            shown.append(f"  first difference: {self.first_difference}")
        shown.extend(
            f"  miss x{count}: {reason}"
            for reason, count in self.reasons.most_common(_REASONS)
        )
        return shown


class ConformReport(BaseModel):
    snapshot: str
    host: str
    cassettes: int
    elsewhere: int
    families: list[FamilyTally]

    def differs(self) -> bool:
        return any(tally.differs for tally in self.families)

    def lines(self) -> list[str]:
        head = [
            f"snapshot {self.snapshot} on {self.host}",
            f"cassettes {self.cassettes}, exchanges on other hosts {self.elsewhere}",
        ]
        body = [line for tally in self.families for line in tally.lines()]
        verdict = "differences found" if self.differs() else "no differences"
        return [*head, *body, verdict]


def _parsed(body: bytes) -> JSONValue | None:
    try:
        parsed: JSONValue = json.loads(body)
    except ValueError:
        return None
    return parsed


def _compared(key: str, item: JSONValue) -> JSONValue:
    match item:
        case dict() if key == _META:
            return {
                name: kept for name, kept in item.items() if name != _NEVER_COMPARED
            }
        case _:
            return item


def _report_body(value: JSONValue | None) -> JSONValue | None:
    match value:
        case dict():
            return {key: _compared(key, item) for key, item in value.items()}
        case _:
            return value


def _minted(ids: IdMap, kind: str, value: JSONValue) -> JSONValue:
    match value:
        case bool():
            return value
        case int():
            return int(ids.minted(kind, str(value)))
        case str():
            return ids.minted(kind, value)
        case _:
            return value


def _parameter(ids: IdMap, name: str, value: JSONValue) -> JSONValue:
    kind = STEPS if name.startswith(_STEP_INPUTS) else DATASETS
    return _minted(ids, kind, value)


def _field(ids: IdMap, key: str, item: JSONValue) -> JSONValue:
    if key in _ACCOUNT_COPIED:
        return field_shape(item)
    if key in _STEP_KEYS:
        return _minted(ids, STEPS, item)
    if key == _STRATEGY_KEY:
        return _minted(ids, STRATEGIES, item)
    match item:
        case dict() if key == _STEPS_KEY:
            return {
                ids.minted(STEPS, name): _derived(ids, one)
                for name, one in item.items()
            }
        case dict() if key == _PARAMETERS_KEY:
            return {name: _parameter(ids, name, one) for name, one in item.items()}
        case _:
            return _derived(ids, item)


def _derived(ids: IdMap, value: JSONValue | None) -> JSONValue | None:
    match value:
        case dict():
            return {key: _field(ids, key, item) for key, item in value.items()}
        case list():
            return [_derived(ids, item) for item in value]
        case _:
            return value


def _items(value: JSONValue | None) -> set[str]:
    match value:
        case list():
            return {json.dumps(item, sort_keys=True) for item in value}
        case _:
            return {json.dumps(value, sort_keys=True)}


def _state_same(kind: str, ours: JSONValue | None, theirs: JSONValue | None) -> bool:
    if kind == _LIST:
        return _items(ours) <= _items(theirs)
    return ours == theirs


def _difference(
    family: str,
    kind: str,
    exchange: Exchange,
    ours: http.Response,
    theirs: bytes,
    ids: IdMap,
) -> str | None:
    if ours.status_code != exchange.status:
        return f"status {ours.status_code}, recorded {exchange.status}"
    mine = ours.content or b""
    match family:
        case "keyed":
            same = mine == theirs
        case "computed":
            same = _report_body(_parsed(mine)) == _report_body(_parsed(theirs))
        case _ if exchange.method != "GET" or exchange.status != _OK:
            same = True
        case "state":
            same = _state_same(
                kind,
                _derived(IdMap(FAKE_USER_ID), _parsed(mine)),
                _derived(ids, _parsed(theirs)),
            )
        case _:
            same = field_shape(_parsed(mine)) == field_shape(_parsed(theirs))
    return None if same else "body"


class _Run:
    def __init__(self, snapshot: Snapshot, store: WireStore) -> None:
        self.store = store
        self.snapshot = snapshot
        self.host = snapshot.manifest.host
        self.addon = AnswerAddon(snapshot, frozenset({self.host}))
        self.tallies: dict[str, FamilyTally] = {}
        self.elsewhere = 0

    def tally(self, family: str) -> FamilyTally:
        return self.tallies.setdefault(family, FamilyTally(family=family))

    def _control(self, route: str, payload: JSONObject) -> None:
        self.addon.respond(
            http.Request.make(
                "POST",
                f"http://localhost/__bench/{route}",
                json.dumps(payload).encode(),
            )
        )

    def cassette(self, cassette: Cassette) -> None:
        name = cassette.header.cassette
        self._control("begin", {"case": name})
        claims: JSONObject = {"sub": "conform", "is_guest": False, "exp": _FOREVER}
        claims[CASE_CLAIM] = name
        cookie = f"Authorization={self.addon.key.sign(claims)}"
        ids = IdMap(FAKE_USER_ID)
        for exchange in cassette.exchanges:
            if exchange.host != self.host:
                self.elsewhere += 1
                continue
            self.one(name, exchange, ids, cookie)
        self._control("end", {"case": name})

    def one(self, name: str, exchange: Exchange, ids: IdMap, cookie: str) -> None:
        path = ids.rewrite_path(exchange.path)
        query = ids.rewrite_query(list(exchange.query))
        body = ids.rewrite_body(exchange.request_bytes().decode()).encode()
        sent = AnswerRequest(
            host=self.host,
            method=exchange.method,
            path=path,
            query=tuple(query),
            body=body,
        )
        shape = sent.shape()
        kind = f"{shape.method} {shape.template}"
        family = (
            _IDENTITY
            if is_current_user(exchange.method, path)
            else family_of(sent) or _UNROUTED
        )
        url = f"https://{self.host}{path}"
        if query:
            url = f"{url}?{urlencode(query)}"
        request = http.Request.make(
            exchange.method, url, body, http.Headers(cookie=cookie)
        )
        responded = self.addon.respond(request)
        tally = self.tally(family)
        tally.sent += 1
        where = f"{name} seq {exchange.seq} {exchange.method} {exchange.path}"
        ours = responded.response
        if ours.status_code == _MISS_STATUS and _MISS_HEADER in ours.headers:
            self._missed(tally, where, ours)
            return
        theirs = (
            b""
            if exchange.response is None
            else self.store.read_body(exchange.response)
        )
        ids.learn(exchange, theirs, ours.content or b"")
        if responded.wait_seconds:
            tally.slow += 1
        if family == _KEYED and self._superseded(sent, exchange):
            tally.superseded += 1
            return
        difference = _difference(family, kind, exchange, ours, theirs, ids)
        if difference is None:
            tally.equal += 1
            return
        tally.differs += 1
        if tally.first_difference is None:
            tally.first_difference = f"{where}: {difference}"

    def _superseded(self, sent: AnswerRequest, exchange: Exchange) -> bool:
        kept = self.snapshot.keyed.answer(sent.key())
        return kept is not None and (kept.status, kept.response) != (
            exchange.status,
            exchange.response,
        )

    @staticmethod
    def _missed(tally: FamilyTally, where: str, ours: http.Response) -> None:
        reason = BenchMiss.model_validate_json(ours.content or b"{}").reason
        if reason == _HALTED:
            tally.halted += 1
            return
        tally.miss += 1
        tally.reasons[reason] += 1
        if tally.first_miss is None:
            tally.first_miss = f"{where}: {reason}"


def conform(snapshot: Snapshot, store: WireStore) -> ConformReport:
    run = _Run(snapshot, store)
    cassettes = 0
    for cassette in store.cassettes():
        cassettes += 1
        run.cassette(cassette)
    return ConformReport(
        snapshot=snapshot.manifest.sha,
        host=run.host,
        cassettes=cassettes,
        elsewhere=run.elsewhere,
        families=[run.tallies[name] for name in sorted(run.tallies)],
    )
