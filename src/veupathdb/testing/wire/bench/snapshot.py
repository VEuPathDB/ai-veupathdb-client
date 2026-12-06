from __future__ import annotations

import hashlib
import shutil
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import TracebackType
from typing import Self

from pydantic import BaseModel, ConfigDict, Field

from veupathdb.testing.wire.bench.facts import FactStore
from veupathdb.testing.wire.bench.from_recordings import (
    SearchDefinitions,
    facts_from_wire,
    search_definitions,
)
from veupathdb.testing.wire.bench.inventory import class_of
from veupathdb.testing.wire.bench.refusals import RefusalConflictError, StepRefusals
from veupathdb.testing.wire.models import Cassette, CassetteHeader, Exchange
from veupathdb.testing.wire.store import WireStore

FACTS = "facts.sqlite"
KEYED = "keyed"
STATE = "state"
SEARCHES = "searches.json"
MANIFEST = "manifest.json"


class SnapshotRefusedError(ValueError):
    pass


class SnapshotInput(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    sha: str
    build: int
    assumed: bool


class SnapshotManifest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    host: str
    build: int
    inputs: list[SnapshotInput]
    keyed: int
    superseded: int
    admitted: list[str] = Field(default_factory=list)
    sha: str


class Admission(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    facts: str
    names: list[str]


class _Sealed(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    host: str
    build: int
    inputs: list[SnapshotInput]
    keyed: int
    superseded: int
    admitted: list[str]
    facts: str
    keyed_store: str
    state_store: str
    searches: str

    @classmethod
    def of(cls, manifest: SnapshotManifest, root: Path, facts: FactStore) -> _Sealed:
        return cls.model_validate(
            {
                **manifest.model_dump(exclude={"sha"}),
                "facts": facts.digest(),
                "keyed_store": store_sha(WireStore(root / KEYED)),
                "state_store": store_sha(WireStore(root / STATE)),
                "searches": hashlib.sha256((root / SEARCHES).read_bytes()).hexdigest(),
            }
        )

    def sha(self) -> str:
        return hashlib.sha256(self.model_dump_json().encode()).hexdigest()


class _Answer(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: int
    response: str | None
    content_type: str
    set_cookies: tuple[str, ...]

    @classmethod
    def of(cls, exchange: Exchange) -> _Answer:
        return cls(
            status=exchange.status,
            response=exchange.response,
            content_type=exchange.content_type,
            set_cookies=tuple(exchange.set_cookies),
        )


class _Held(BaseModel):
    model_config = ConfigDict(frozen=True)

    exchange: Exchange
    header: CassetteHeader
    store_root: Path

    def answer(self) -> _Answer:
        return _Answer.of(self.exchange)


class KeyedAnswers:
    def __init__(self, store: WireStore) -> None:
        self._store = store
        cassette = store.read_cassette(KEYED)
        exchanges = [] if cassette is None else cassette.exchanges
        self._by_key = {exchange.key(): exchange for exchange in exchanges}

    def __iter__(self) -> Iterator[Exchange]:
        return iter(self._by_key.values())

    def answer(self, key: str) -> Exchange | None:
        return self._by_key.get(key)

    def body(self, exchange: Exchange) -> bytes:
        return (
            b""
            if exchange.response is None
            else self._store.read_body(exchange.response)
        )


def keyed_store(snap: Path) -> KeyedAnswers:
    return KeyedAnswers(WireStore(snap / KEYED))


def _recorded(exchange: Exchange) -> tuple[str, int, str | None]:
    return (exchange.key(), exchange.status, exchange.response)


class StateRecordings:
    def __init__(self, store: WireStore) -> None:
        self._store = store
        cassette = store.read_cassette(STATE)
        self._exchanges = [] if cassette is None else cassette.exchanges
        self._held = {
            exchange.response
            for exchange in self._exchanges
            if exchange.response is not None
        }
        self._recorded = {_recorded(exchange) for exchange in self._exchanges}

    def holds(self, exchange: Exchange) -> bool:
        return _recorded(exchange) in self._recorded

    def __iter__(self) -> Iterator[Exchange]:
        return iter(self._exchanges)

    def body(self, exchange: Exchange) -> bytes | None:
        if exchange.response is None or exchange.response not in self._held:
            return None
        return self._store.read_body(exchange.response)


def state_store(snap: Path) -> StateRecordings:
    return StateRecordings(WireStore(snap / STATE))


class Snapshot:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.manifest = SnapshotManifest.model_validate_json(
            (root / MANIFEST).read_text()
        )
        self.keyed = keyed_store(root)
        self.state = state_store(root)
        searches = SearchDefinitions.model_validate_json((root / SEARCHES).read_bytes())
        self.record_types = searches.record_types
        self.taking_a_step = searches.taking_a_step
        self.facts = FactStore.open_read_only(root / FACTS)
        sealed = _Sealed.of(self.manifest, root, self.facts)
        if sealed.sha() != self.manifest.sha:
            self.facts.close()
            message = f"the snapshot at {root} does not match its manifest sha"
            raise SnapshotRefusedError(message)

    def close(self) -> None:
        self.facts.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.close()


def store_sha(store: WireStore) -> str:
    digest = hashlib.sha256()
    for cassette in store.cassettes():
        digest.update(cassette.header.model_dump_json().encode())
        for exchange in cassette.exchanges:
            digest.update(exchange.model_dump_json().encode())
            if exchange.response is not None:
                store.read_body(exchange.response)
    return digest.hexdigest()


def _input(store: WireStore, host: str, assume: int | None) -> SnapshotInput:
    named = sorted(
        {
            cassette.header.builds[host]
            for cassette in store.cassettes()
            if host in cassette.header.builds
        }
    )
    sha = store_sha(store)
    if len(named) > 1:
        builds = ", ".join(str(build) for build in named)
        message = f"the input {store.root} names builds {builds} for {host}"
        raise SnapshotRefusedError(message)
    if named:
        return SnapshotInput(sha=sha, build=named[0], assumed=False)
    if assume is None:
        message = f"the input {store.root} names no build for {host}; assume one"
        raise SnapshotRefusedError(message)
    return SnapshotInput(sha=sha, build=assume, assumed=True)


def _one_build(inputs: Sequence[SnapshotInput]) -> int:
    builds = sorted({one.build for one in inputs})
    if len(builds) != 1:
        named = " and ".join(str(build) for build in builds)
        message = f"the inputs are on builds {named}"
        raise SnapshotRefusedError(message)
    return builds[0]


def _keyed_on(exchange: Exchange, host: str) -> bool:
    return exchange.host == host and class_of(exchange.method, exchange.path) == "keyed"


def _newest(store: WireStore, host: str) -> tuple[dict[str, _Held], int]:
    held: dict[str, _Held] = {}
    superseded: set[str] = set()
    cassettes = sorted(
        store.cassettes(),
        key=lambda cassette: (cassette.header.recorded_at, cassette.header.cassette),
    )
    for cassette in cassettes:
        for exchange in cassette.exchanges:
            if not _keyed_on(exchange, host):
                continue
            one = _Held(
                exchange=exchange, header=cassette.header, store_root=store.root
            )
            key = exchange.key()
            before = held.get(key)
            if before is not None and before.answer() != one.answer():
                superseded.add(key)
            held[key] = one
    return held, len(superseded)


def _keyed(stores: Sequence[WireStore], host: str) -> tuple[list[_Held], int]:
    merged: dict[str, _Held] = {}
    superseded = 0
    for store in stores:
        newest, replaced = _newest(store, host)
        superseded += replaced
        for key, held in newest.items():
            before = merged.get(key)
            if before is not None and before.answer() != held.answer():
                message = f"the key {key} is answered otherwise by two inputs"
                raise SnapshotRefusedError(message)
            merged.setdefault(key, held)
    return [merged[key] for key in sorted(merged)], superseded


def _write_held(held: list[_Held], root: Path, name: str) -> WireStore:
    target = WireStore(root)
    exchanges: list[Exchange] = []
    for seq, one in enumerate(held):
        exchange = one.exchange
        if exchange.response is not None:
            body = WireStore(one.store_root).read_body(exchange.response)
            target.put_body(body)
        exchanges.append(exchange.model_copy(update={"seq": seq, "epoch": 0}))
    newest = max((one.header.recorded_at for one in held), default=None)
    if newest is not None:
        target.write_cassette(
            Cassette(
                header=CassetteHeader(cassette=name, recorded_at=newest),
                exchanges=exchanges,
            )
        )
    return target


def _state(stores: Sequence[WireStore], host: str) -> list[_Held]:
    return [
        _Held(exchange=exchange, header=cassette.header, store_root=store.root)
        for store in stores
        for cassette in sorted(
            store.cassettes(),
            key=lambda cassette: (
                cassette.header.recorded_at,
                cassette.header.cassette,
            ),
        )
        for exchange in cassette.exchanges
        if exchange.host == host and class_of(exchange.method, exchange.path) == "state"
    ]


def _unread(exchange: Exchange) -> bytes:
    del exchange
    return b""


def _build(
    given: Sequence[WireStore],
    host: str,
    root: Path,
    assume: int | None,
    admission: Admission | None,
) -> SnapshotManifest:
    read = sorted(
        ((_input(store, host, assume), store) for store in given),
        key=lambda pair: pair[0].sha,
    )
    inputs = [one for one, _ in read]
    stores = [store for _, store in read]
    build = _one_build(inputs)
    held, superseded = _keyed(stores, host)
    keyed = _write_held(held, root / KEYED, KEYED)
    state = _write_held(_state(stores, host), root / STATE, STATE)
    definitions = search_definitions(stores, host)
    try:
        StepRefusals(StateRecordings(state), _unread, definitions.record_types)
    except RefusalConflictError as error:
        raise SnapshotRefusedError(str(error)) from error
    searches = definitions.model_dump_json().encode()
    (root / SEARCHES).write_bytes(searches)
    facts_from_wire(stores, host, root / FACTS)
    with FactStore.open(root / FACTS) as facts:
        facts_sha = facts.digest()
    if admission is not None and admission.facts != facts_sha:
        message = (
            f"the admission evidence is for facts {admission.facts}, "
            f"not the facts {facts_sha} this snapshot holds"
        )
        raise SnapshotRefusedError(message)
    sealed = _Sealed(
        host=host,
        build=build,
        inputs=inputs,
        keyed=len(held),
        superseded=superseded,
        admitted=[] if admission is None else sorted(set(admission.names)),
        facts=facts_sha,
        keyed_store=store_sha(keyed),
        state_store=store_sha(state),
        searches=hashlib.sha256(searches).hexdigest(),
    )
    manifest = SnapshotManifest.model_validate(
        {
            **sealed.model_dump(include=set(SnapshotManifest.model_fields)),
            "sha": sealed.sha(),
        }
    )
    (root / MANIFEST).write_text(manifest.model_dump_json(indent=2) + "\n")
    return manifest


def write_snapshot(
    stores: Sequence[WireStore],
    host: str,
    out: Path,
    assume_build: int | None = None,
    admission: Admission | None = None,
) -> SnapshotManifest:
    if out.exists():
        message = f"{out} already exists; a snapshot is written once"
        raise SnapshotRefusedError(message)
    out.parent.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix=f".{out.name}.", dir=out.parent))
    try:
        manifest = _build(stores, host, scratch, assume_build, admission)
    except BaseException:
        shutil.rmtree(scratch)
        raise
    scratch.rename(out)
    return manifest
