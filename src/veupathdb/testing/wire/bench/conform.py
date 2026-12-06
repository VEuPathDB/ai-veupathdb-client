from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Callable, Iterable
from datetime import datetime
from urllib.parse import urlencode

from mitmproxy import http
from pydantic import BaseModel, Field, ValidationError

from veupathdb.json_types import JSONObject, JSONValue
from veupathdb.testing.wire.addon import is_current_user
from veupathdb.testing.wire.bench.answer import state
from veupathdb.testing.wire.bench.answer.addon import (
    AnswerAddon,
    BenchMiss,
    JudgingAddon,
)
from veupathdb.testing.wire.bench.answer.judged import (
    ACCOUNT_LISTINGS,
    CREATED,
    LIST,
    list_reordered,
    list_without,
    parsed,
    state_same,
)
from veupathdb.testing.wire.bench.answer.model import AnswerRequest
from veupathdb.testing.wire.bench.answer.route import family_of
from veupathdb.testing.wire.bench.facts import Missing
from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.bench.races import Race, RaceKind, deleted_in_flight
from veupathdb.testing.wire.bench.shapes import field_shape
from veupathdb.testing.wire.bench.snapshot import Admission, Snapshot
from veupathdb.testing.wire.bench.wdk_bodies import ReportAnswer
from veupathdb.testing.wire.idmap import IdMap, segments
from veupathdb.testing.wire.key import FAKE_USER_ID
from veupathdb.testing.wire.models import (
    Cassette,
    CassetteHeader,
    Exchange,
)
from veupathdb.testing.wire.signing import CASE_CLAIM
from veupathdb.testing.wire.store import WireStore

_IDENTITY = "identity"
_KEYED = "keyed"
_UNROUTED = "none"
_NEVER_COMPARED = "cachePreviouslyExisted"
_META = "meta"
_FOREVER = 4102444800
_MISS_STATUS = 418
_OK = 200
_MISS_HEADER = "X-Bench-Miss"
_HALTED = "halted"

_REASONS = 8
_STATE = "state"
_COMPUTED = "computed"
_STANDARD = "/reports/standard"
_APP = "GET /{p}/app"
_DEPENDENT = "dependentParams"
_BUNDLE = re.compile(rb"site-client\.bundle-([0-9a-f]+)\.js")
_SITE_CONTENT = frozenset({_KEYED})


class HandlerTally(BaseModel):
    handler: str
    sent: int = 0
    equal: int = 0
    differs: int = 0

    def judged(self) -> int:
        return self.equal + self.differs

    def line(self) -> str:
        return (
            f"  {self.handler}: sent {self.sent}, judged {self.judged()},"
            f" equal {self.equal}, differs {self.differs}"
        )


class FamilyTally(BaseModel):
    family: str
    sent: int = 0
    equal: int = 0
    superseded: int = 0
    differs: int = 0
    miss: int = 0
    halted: int = 0
    slow: int = 0
    other_build: int = 0
    unfed: int = 0
    exempt: int = 0
    first_difference: str | None = None
    first_miss: str | None = None
    reasons: Counter[str] = Field(default_factory=Counter)
    handlers: dict[str, HandlerTally] = Field(default_factory=dict)

    def handler(self, kind: str) -> HandlerTally:
        return self.handlers.setdefault(kind, HandlerTally(handler=kind))

    def line(self) -> str:
        return (
            f"{self.family}: sent {self.sent}, equal {self.equal},"
            f" superseded {self.superseded}, differs {self.differs}, miss {self.miss}, halted {self.halted},"
            f" slow {self.slow}, other build {self.other_build}, unfed {self.unfed},"
            f" exempt {self.exempt}"
        )

    def lines(self) -> list[str]:
        shown = [self.line()]
        shown.extend(self.handlers[name].line() for name in sorted(self.handlers))
        if self.first_difference is not None:
            shown.append(f"  first difference: {self.first_difference}")
        shown.extend(
            f"  miss x{count}: {reason}"
            for reason, count in self.reasons.most_common(_REASONS)
        )
        return shown


class AttributeTally(BaseModel):
    compared: int = 0
    equal: int = 0

    def line(self, name: str) -> str:
        return f"attribute {name}: compared {self.compared}, equal {self.equal}"


class ConformReport(BaseModel):
    snapshot: str
    facts: str
    host: str
    judging: bool
    cassettes: int
    elsewhere: int
    families: list[FamilyTally]
    unjudged: list[str]
    attributes: dict[str, AttributeTally] = Field(default_factory=dict)

    def admission(self) -> Admission:
        return Admission(facts=self.facts, names=self.admissible())

    def admissible(self) -> list[str]:
        return sorted(
            name
            for name, tally in self.attributes.items()
            if tally.compared and tally.equal == tally.compared
        )

    def differs(self) -> bool:
        return any(tally.differs for tally in self.families)

    def failed(self, *, require_judged: bool) -> bool:
        return self.differs() or (require_judged and bool(self.unjudged))

    def lines(self) -> list[str]:
        mode = "judging" if self.judging else "serving"
        head = [
            f"snapshot {self.snapshot} on {self.host}, {mode}",
            f"cassettes {self.cassettes}, exchanges on other hosts {self.elsewhere}",
        ]
        body = [line for tally in self.families for line in tally.lines()]
        body.append(
            f"state handlers never judged: {', '.join(self.unjudged) or 'none'}"
        )
        body.extend(
            self.attributes[name].line(name) for name in sorted(self.attributes)
        )
        verdict = "differences found" if self.differs() else "no differences"
        return [*head, *body, verdict]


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


def _canonical_entry(key: str, item: JSONValue) -> JSONValue:
    match item:
        case list() if key == _DEPENDENT:
            return sorted((_canonical(one) for one in item), key=json.dumps)
        case _:
            return _canonical(item)


def _canonical(value: JSONValue) -> JSONValue:
    match value:
        case dict():
            return {key: _canonical_entry(key, item) for key, item in value.items()}
        case list():
            return [_canonical(item) for item in value]
        case _:
            return value


def _deploy(
    exchanges: Iterable[Exchange], body: Callable[[Exchange], bytes]
) -> str | None:
    for exchange in exchanges:
        if (
            f"{exchange.method} {shape_of(exchange.method, exchange.path).template}"
            == _APP
        ):
            found = _BUNDLE.search(body(exchange))
            if found is not None:
                return found.group(1).decode()
    return None


def _keyed_same(mine: bytes, theirs: bytes) -> bool:
    ours, held = parsed(mine), parsed(theirs)
    if ours is None or held is None:
        return mine == theirs
    return _canonical(ours) == _canonical(held)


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
            same = _keyed_same(mine, theirs)
        case "computed":
            same = _report_body(parsed(mine)) == _report_body(parsed(theirs))
        case "state":
            same = state_same(kind, mine, theirs, ids)
        case _ if exchange.method != "GET" or exchange.status != _OK:
            same = True
        case _:
            same = field_shape(parsed(mine)) == field_shape(parsed(theirs))
    return None if same else "body"


class _Run:
    def __init__(
        self,
        snapshot: Snapshot,
        store: WireStore,
        *,
        judging: bool,
        races: Iterable[Race],
    ) -> None:
        self.store = store
        self.races: dict[tuple[str, int], RaceKind] = {
            (race.cassette, race.seq): race.kind for race in races
        }
        self.exchanges: list[Exchange] = []
        self.snapshot = snapshot
        self.host = snapshot.manifest.host
        hosts = frozenset({self.host})
        self.addon: AnswerAddon | JudgingAddon = (
            JudgingAddon(snapshot, hosts) if judging else AnswerAddon(snapshot, hosts)
        )
        self.tallies: dict[str, FamilyTally] = {}
        self.attributes: dict[str, AttributeTally] = {}
        self.elsewhere = 0
        self.missed = False
        self.unfed: set[str] = set()
        self.deployed = _deploy(snapshot.keyed, snapshot.keyed.body)
        self.deploy: str | None = None
        self.windows = self._windows()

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
        self.missed = False
        self.unfed = set()
        self.deploy = self._deploy_of(cassette)
        self.exchanges = list(cassette.exchanges)
        for exchange in cassette.exchanges:
            if exchange.host != self.host:
                self.elsewhere += 1
                continue
            self.one(cassette.header, exchange, ids, cookie)
        self._control("end", {"case": name})

    def _sent(
        self, exchange: Exchange, ids: IdMap, cookie: str
    ) -> tuple[AnswerRequest, http.Request]:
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
        url = f"https://{self.host}{path}"
        if query:
            url = f"{url}?{urlencode(query)}"
        request = http.Request.make(
            exchange.method, url, body, http.Headers(cookie=cookie)
        )
        return sent, request

    def one(
        self, header: CassetteHeader, exchange: Exchange, ids: IdMap, cookie: str
    ) -> None:
        sent, request = self._sent(exchange, ids, cookie)
        shape = sent.shape()
        kind = f"{shape.method} {shape.template}"
        family = (
            _IDENTITY
            if is_current_user(exchange.method, sent.path)
            else family_of(sent) or _UNROUTED
        )
        tally = self.tally(family)
        tally.sent += 1
        tally.handler(kind).sent += 1
        if family == _COMPUTED and kind.endswith(_STANDARD) and exchange.status == _OK:
            self._evidence(self._body(exchange))
        if self.unfed & set(segments(exchange.path)):
            tally.unfed += 1
            return
        responded = self.addon.respond(request)
        where = (
            f"{header.cassette} seq {exchange.seq} {exchange.method} {exchange.path}"
        )
        ours = responded.response
        theirs = self._body(exchange)
        if ours.status_code == _MISS_STATUS and _MISS_HEADER in ours.headers:
            self._missed(tally, where, ours)
            self.missed = True
            if not self.addon.halts:
                self._fed(header.cassette, kind, sent, exchange, theirs)
            return
        if self.missed:
            tally.halted += 1
        ids.learn(exchange, theirs, ours.content or b"")
        if responded.wait_seconds:
            tally.slow += 1
        if family == _KEYED and self._superseded(sent, exchange):
            tally.superseded += 1
        difference = _difference(family, kind, exchange, ours, theirs, ids)
        raced = (
            difference is not None
            and kind == LIST
            and self._raced(header, exchange, ours.content or b"", theirs, ids)
        )
        self._settled(tally, header, kind, where, difference, raced=raced)

    def _raced(
        self,
        header: CassetteHeader,
        exchange: Exchange,
        mine: bytes,
        theirs: bytes,
        ids: IdMap,
    ) -> bool:
        match self.races.get((header.cassette, exchange.seq)):
            case "order":
                return list_reordered(mine, theirs, ids)
            case "in_flight_delete":
                deleted = deleted_in_flight(self.exchanges, exchange.seq, self._body)
                return deleted is not None and list_without(mine, theirs, ids, deleted)
            case None:
                return False

    def _settled(
        self,
        tally: FamilyTally,
        header: CassetteHeader,
        kind: str,
        where: str,
        difference: str | None,
        *,
        raced: bool,
    ) -> None:
        if difference is None:
            self._judged(tally, kind, where, None)
        elif raced:
            tally.exempt += 1
        elif self._elsewhere(header, tally.family, kind):
            tally.other_build += 1
        else:
            self._judged(tally, kind, where, difference)

    @staticmethod
    def _judged(
        tally: FamilyTally, kind: str, where: str, difference: str | None
    ) -> None:
        handler = tally.handler(kind)
        if difference is None:
            tally.equal += 1
            handler.equal += 1
            return
        tally.differs += 1
        handler.differs += 1
        if tally.first_difference is None:
            tally.first_difference = f"{where}: {difference}"

    def _fed(
        self,
        case: str,
        kind: str,
        sent: AnswerRequest,
        exchange: Exchange,
        theirs: bytes,
    ) -> None:
        match self.addon:
            case JudgingAddon() if exchange.status == _OK:
                self.addon.feed(case, sent)
            case _:
                return
        match parsed(theirs) if kind in CREATED else None:
            case {"id": int() | str() as made}:
                self.unfed.add(str(made))
            case _:
                pass

    def _own_deploy(self, cassette: Cassette) -> str | None:
        return _deploy(
            [one for one in cassette.exchanges if one.host == self.host], self._body
        )

    def _windows(self) -> dict[str, tuple[datetime, datetime]]:
        seen: dict[str, list[datetime]] = {}
        for cassette in self.store.cassettes():
            deploy = self._own_deploy(cassette)
            if deploy is not None:
                seen.setdefault(deploy, []).append(cassette.header.recorded_at)
        return {deploy: (min(at), max(at)) for deploy, at in seen.items()}

    def _deploy_of(self, cassette: Cassette) -> str | None:
        own = self._own_deploy(cassette)
        if own is not None:
            return own
        at = cassette.header.recorded_at
        inside = [d for d, (first, last) in self.windows.items() if first <= at <= last]
        return inside[0] if len(inside) == 1 else None

    def _evidence(self, theirs: bytes) -> None:
        try:
            shown = ReportAnswer.model_validate_json(theirs)
        except ValidationError:
            return
        facts = self.snapshot.facts
        for record in shown.records:
            i = facts.index.index_of(record.id.transcript)
            if i is None:
                continue
            for name, value in record.attributes.items():
                held = facts.attribute(i, name)
                if isinstance(held, Missing):
                    continue
                tally = self.attributes.setdefault(name, AttributeTally())
                tally.compared += 1
                tally.equal += held == value

    def _body(self, exchange: Exchange) -> bytes:
        return (
            b""
            if exchange.response is None
            else self.store.read_body(exchange.response)
        )

    def _elsewhere(self, header: CassetteHeader, family: str, kind: str) -> bool:
        if family not in _SITE_CONTENT and kind not in ACCOUNT_LISTINGS:
            return False
        built = header.builds.get(self.host)
        return built not in {None, self.snapshot.manifest.build} or (
            None not in {self.deploy, self.deployed} and self.deploy != self.deployed
        )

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


def conform(
    snapshot: Snapshot,
    store: WireStore,
    *,
    judging: bool = False,
    races: Iterable[Race] = (),
) -> ConformReport:
    run = _Run(snapshot, store, judging=judging, races=races)
    cassettes = 0
    for cassette in store.cassettes():
        cassettes += 1
        run.cassette(cassette)
    judged = {
        name
        for name, one in run.tallies.get(
            _STATE, FamilyTally(family=_STATE)
        ).handlers.items()
        if one.judged()
    }
    return ConformReport(
        snapshot=snapshot.manifest.sha,
        facts=snapshot.facts.digest(),
        host=run.host,
        judging=judging,
        cassettes=cassettes,
        elsewhere=run.elsewhere,
        families=[run.tallies[name] for name in sorted(run.tallies)],
        unjudged=sorted(state.SERVED - judged),
        attributes=run.attributes,
    )
