from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from veupathdb.json_types import JSONValue
from veupathdb.testing.wire.key import canonical_body, exchange_key
from veupathdb.testing.wire.models import Cassette, Exchange

MissReason = Literal["unrecorded", "used-up", "host", "no-cassette", "claims"]


class Miss(BaseModel):
    model_config = ConfigDict(frozen=True)

    cassette: str
    method: str
    host: str
    path: str
    reason: MissReason
    body: str | None = None
    nearest: str = ""
    differences: list[str] = Field(default_factory=list)


_STEP_ID_KEYS = frozenset({"stepId", "rootStepId"})
_STEP_IN_PATH = re.compile(r"(/steps/)(\d+)")
_TREE_WRITE = re.compile(r"/users/[^/]+/strategies(?:/[^/]+/step-tree)?$")


class _Node(BaseModel):
    model_config = ConfigDict(extra="ignore")

    step_id: int = Field(alias="stepId")
    primary_input: _Node | None = Field(default=None, alias="primaryInput")
    secondary_input: _Node | None = Field(default=None, alias="secondaryInput")


class _TreeWrite(BaseModel):
    model_config = ConfigDict(extra="ignore")

    step_tree: _Node | None = Field(default=None, alias="stepTree")


def _placed(node: _Node, created: Mapping[int, str], signs: dict[int, str]) -> str:
    own = created.get(node.step_id, str(node.step_id))
    inputs = [
        _placed(child, created, signs)
        for child in (node.primary_input, node.secondary_input)
        if child is not None
    ]
    if not inputs:
        return own
    digest = hashlib.sha256("|".join([own, *inputs]).encode()).hexdigest()[:12]
    signs[node.step_id] = f"step-{digest}"
    return signs[node.step_id]


def _place_tree(
    method: str,
    path: str,
    body: bytes,
    created: Mapping[int, str],
    signs: dict[int, str],
) -> None:
    if method not in {"POST", "PUT"} or not _TREE_WRITE.search(path) or not body:
        return
    try:
        tree = _TreeWrite.model_validate_json(body).step_tree
    except ValidationError:
        return
    if tree is not None:
        _placed(tree, created, signs)


def _step_sign(item: JSONValue, signs: Mapping[int, str]) -> JSONValue:
    match item:
        case int() if item in signs:
            return signs[item]
        case _:
            return item


def _signed(value: JSONValue, signs: Mapping[int, str]) -> JSONValue:
    match value:
        case dict():
            return {
                key: _step_sign(item, signs)
                if key in _STEP_ID_KEYS
                else _signed(item, signs)
                for key, item in value.items()
            }
        case list():
            return [_signed(item, signs) for item in value]
        case _:
            return value


def signed_key(exchange: Exchange, signs: Mapping[int, str]) -> str:
    return sent_key(
        exchange.host,
        exchange.method,
        exchange.path,
        exchange.query,
        exchange.request_bytes(),
        signs,
    )


def sent_key(
    host: str,
    method: str,
    path: str,
    query: list[tuple[str, str]],
    body: bytes,
    signs: Mapping[int, str],
) -> str:
    path = _STEP_IN_PATH.sub(
        lambda m: m.group(1) + signs.get(int(m.group(2)), m.group(2)), path
    )
    try:
        parsed: JSONValue = json.loads(body) if body else None
    except ValueError:
        return exchange_key(host, method, path, query, body)
    if parsed is None:
        return exchange_key(host, method, path, query, body)
    return exchange_key(
        host, method, path, query, json.dumps(_signed(parsed, signs)).encode()
    )


class Played:
    def __init__(self, cassette: Cassette, signs: Mapping[int, str]) -> None:
        self.cassette = cassette
        self._created = dict(signs)
        self._signs = dict(signs)
        self._writes: dict[str, list[Exchange]] = defaultdict(list)
        self._reads: dict[str, list[Exchange]] = defaultdict(list)
        recorded = dict(signs)
        for exchange in sorted(cassette.exchanges, key=lambda e: e.seq):
            held = self._writes if exchange.is_write() else self._reads
            held[signed_key(exchange, recorded)].append(exchange)
            _place_tree(
                exchange.method,
                exchange.path,
                exchange.request_bytes(),
                self._created,
                recorded,
            )
        self.epoch = 0
        self._written: dict[str, int] = {}
        self._read: dict[tuple[str, int], int] = {}

    def rewind(self) -> None:
        self.epoch = 0
        self._signs = dict(self._created)
        self._written = {}
        self._read = {}

    def sent(
        self,
        host: str,
        method: str,
        path: str,
        query: list[tuple[str, str]],
        body: bytes,
    ) -> str:
        key = sent_key(host, method, path, query, body, self._signs)
        _place_tree(method, path, body, self._created, self._signs)
        return key

    def take(self, key: str, *, write: bool) -> Exchange | None:
        if write:
            return self._take_write(key)
        return self._take_read(key)

    def _take_write(self, key: str) -> Exchange | None:
        queue = self._writes.get(key, [])
        sent = self._written.get(key, 0)
        if sent >= len(queue):
            return None
        self._written[key] = sent + 1
        self.epoch += 1
        return queue[sent]

    def _take_read(self, key: str) -> Exchange | None:
        recorded = self._reads.get(key, [])
        at_epoch = [e for e in recorded if e.epoch == self.epoch]
        if at_epoch:
            taken = self._read.get((key, self.epoch), 0)
            self._read[key, self.epoch] = taken + 1
            return at_epoch[min(taken, len(at_epoch) - 1)]
        before = [e for e in recorded if e.epoch < self.epoch]
        if before:
            return before[-1]
        return recorded[0] if recorded else None

    def knows(self, key: str) -> bool:
        return key in self._writes or key in self._reads

    def unsent_writes(self) -> list[Exchange]:
        return sorted(
            (
                exchange
                for key, queue in self._writes.items()
                for exchange in queue[self._written.get(key, 0) :]
            ),
            key=lambda e: e.seq,
        )


def _parsed(body: bytes) -> JSONValue:
    text = canonical_body(body)
    try:
        parsed: JSONValue = json.loads(text) if text else None
    except ValueError:
        return text
    return parsed


def _differences(recorded: JSONValue, sent: JSONValue, at: str = "$") -> list[str]:
    match recorded, sent:
        case dict(), dict():
            return [
                difference
                for name in sorted(recorded.keys() | sent.keys())
                for difference in _differences(
                    recorded.get(name), sent.get(name), f"{at}.{name}"
                )
            ]
        case list(), list() if len(recorded) == len(sent):
            return [
                difference
                for index, (old, new) in enumerate(zip(recorded, sent, strict=True))
                for difference in _differences(old, new, f"{at}[{index}]")
            ]
        case _ if recorded == sent:
            return []
        case _:
            return [f"{at}: {json.dumps(recorded)} -> {json.dumps(sent)}"]


def nearest_difference(
    cassette: Cassette, method: str, host: str, path: str, body: bytes
) -> tuple[str, list[str]]:
    sent = _parsed(body)
    candidates = [
        _differences(_parsed(exchange.request_bytes()), sent)
        for exchange in cassette.exchanges
        if (exchange.method, exchange.host, exchange.path) == (method, host, path)
    ]
    if not candidates:
        return "", []
    return f"{method} {host} {path}", min(candidates, key=len)


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def render_misses(cassette: str, misses: list[Miss], unsent: list[Exchange]) -> str:
    parts = []
    if misses:
        parts.append(
            _count(
                len(misses), "request has no recording", "requests have no recording"
            )
        )
    if unsent:
        parts.append(
            _count(
                len(unsent),
                "recorded write was not sent",
                "recorded writes were not sent",
            )
        )
    lines = [f"WDK replay: {', '.join(parts)} ({cassette})."]
    for miss in misses:
        lines.append(f"  {miss.method} {miss.host} {miss.path}")
        if miss.reason != "unrecorded":
            lines.append(f"    {miss.reason}")
        lines.extend(
            f"    nearest recording differs at {difference}"
            for difference in miss.differences[:5]
        )
    lines.extend(
        f"  recorded but not sent: {e.method} {e.host} {e.path}" for e in unsent
    )
    return "\n".join(lines)
