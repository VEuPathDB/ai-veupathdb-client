from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.records import Counts, RecordId, RecordIndex

_SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    idx INTEGER PRIMARY KEY,
    gene TEXT NOT NULL,
    transcript TEXT NOT NULL UNIQUE,
    project TEXT NOT NULL,
    organism TEXT
);
CREATE TABLE IF NOT EXISTS attributes (
    record INTEGER NOT NULL,
    name TEXT NOT NULL,
    value TEXT,
    PRIMARY KEY (record, name)
);
CREATE TABLE IF NOT EXISTS leaves (
    key TEXT PRIMARY KEY,
    search TEXT NOT NULL,
    parameters TEXT NOT NULL,
    status INTEGER NOT NULL,
    total INTEGER NOT NULL,
    display INTEGER NOT NULL,
    bits BLOB,
    record_order TEXT,
    ms REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS ortholog_reads (
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    syntenic INTEGER NOT NULL,
    PRIMARY KEY (source, target, syntenic)
);
CREATE TABLE IF NOT EXISTS ortholog_cuts (
    source TEXT NOT NULL,
    target TEXT NOT NULL,
    syntenic INTEGER NOT NULL,
    PRIMARY KEY (source, target, syntenic)
);
CREATE TABLE IF NOT EXISTS relations (
    source TEXT NOT NULL,
    target_organism TEXT NOT NULL,
    syntenic INTEGER NOT NULL,
    gene TEXT NOT NULL,
    target INTEGER NOT NULL,
    PRIMARY KEY (source, target_organism, syntenic, gene, target)
);
CREATE TABLE IF NOT EXISTS universes (
    organism TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS parameter_values (
    search TEXT NOT NULL,
    name TEXT NOT NULL,
    sent TEXT NOT NULL,
    read TEXT NOT NULL,
    PRIMARY KEY (search, name, sent)
);
CREATE TABLE IF NOT EXISTS aliases (
    organism TEXT NOT NULL,
    alias TEXT NOT NULL,
    gene TEXT NOT NULL,
    PRIMARY KEY (organism, alias, gene)
);
CREATE TABLE IF NOT EXISTS alias_reads (
    organism TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS site_organisms (
    organism TEXT PRIMARY KEY
);
"""

SqlValue = bytes | str | int | float | None
_DUMPS: dict[str, str] = {
    "alias_reads": "SELECT * FROM alias_reads",
    "aliases": "SELECT * FROM aliases",
    "attributes": "SELECT * FROM attributes",
    "leaves": "SELECT * FROM leaves",
    "ortholog_cuts": "SELECT * FROM ortholog_cuts",
    "ortholog_reads": "SELECT * FROM ortholog_reads",
    "parameter_values": "SELECT * FROM parameter_values",
    "records": "SELECT * FROM records",
    "relations": "SELECT * FROM relations",
    "site_organisms": "SELECT * FROM site_organisms",
    "universes": "SELECT * FROM universes",
}
_PARAMETERS = TypeAdapter(dict[str, str])
_ORDER = TypeAdapter(list[int])


class Missing(BaseModel, frozen=True):
    what: str


class OrthologRead(BaseModel, frozen=True):
    source: str
    target: str
    syntenic: bool

    def key(self) -> tuple[str, str, bool]:
        return self.source, self.target, self.syntenic

    def name(self) -> str:
        syntenic = "yes" if self.syntenic else "no"
        return f"{self.source} -> {self.target} syntenic={syntenic}"


class UniverseRecord(BaseModel, frozen=True):
    id: RecordId
    organism: str
    attributes: dict[str, str | None] = Field(default_factory=dict)


def _typed(value: SqlValue) -> list[str | None]:
    match value:
        case None:
            return ["null", None]
        case bytes():
            return ["blob", value.hex()]
        case str():
            return ["text", value]
        case int():
            return ["integer", str(value)]
        case float():
            return ["real", repr(value)]


def _agree(fact: str, what: str, held: object, read: object) -> None:
    if held != read:
        message = f"{fact} has two reads with other {what}"
        raise ValueError(message)


class Relation(BaseModel, frozen=True):
    gene: str = Field(min_length=1)
    target: int = Field(ge=0)


class Leaf(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    search: str
    parameters: dict[str, str]
    status: int
    counts: Counts
    bits: FrozenBitMap | None
    order: list[int] | None
    ms: float

    def detail(self) -> tuple[bool, bool]:
        return self.bits is not None, self.order is not None


class _LeafRow(BaseModel, frozen=True):
    search: str
    parameters: str
    status: int
    total: int
    display: int
    bits: bytes | None
    record_order: str | None
    ms: float

    def leaf(self) -> Leaf:
        return Leaf(
            search=self.search,
            parameters=_PARAMETERS.validate_json(self.parameters),
            status=self.status,
            counts=Counts(total=self.total, display=self.display),
            bits=None if self.bits is None else FrozenBitMap.deserialize(self.bits),
            order=None
            if self.record_order is None
            else _ORDER.validate_json(self.record_order),
            ms=self.ms,
        )


class FactStore:
    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db
        rows = db.execute(
            "SELECT gene, transcript, project, organism FROM records ORDER BY idx"
        ).fetchall()
        self.index = RecordIndex(
            (RecordId.model_validate(dict(row)) for row in rows),
            self._put_record,
        )
        self._organisms: dict[int, str] = {}
        self._by_organism: dict[str, list[int]] = {}
        for i, row in enumerate(rows):
            if row["organism"] is not None:
                self._place(i, row["organism"])

    @classmethod
    def open(cls, path: Path) -> FactStore:
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        db.executescript(_SCHEMA)
        return cls(db)

    @classmethod
    def open_read_only(cls, path: Path) -> FactStore:
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        db.row_factory = sqlite3.Row
        return cls(db)

    def commit(self) -> None:
        self._db.commit()

    def digest(self) -> str:
        tables = {
            row[0]
            for row in self._db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if tables != _DUMPS.keys():
            message = f"the fact store holds tables {sorted(tables)}"
            raise ValueError(message)
        dumped = {
            table: sorted(
                json.dumps([_typed(value) for value in row])
                for row in self._db.execute(query)
            )
            for table, query in _DUMPS.items()
        }
        canonical = json.dumps(dumped, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    def close(self) -> None:
        self._db.commit()
        self._db.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if error is None:
            self.close()
            return
        self._db.rollback()
        self._db.close()

    def _put_record(self, i: int, record: RecordId) -> None:
        self._db.execute(
            "INSERT INTO records (idx, gene, transcript, project) VALUES (?, ?, ?, ?)",
            (i, record.gene, record.transcript, record.project),
        )

    def _check_leaf(self, key: str, leaf: Leaf) -> None:
        if leaf.bits is None:
            if leaf.order is not None:
                message = f"leaf {key} has a record order but no records"
                raise ValueError(message)
            return
        counted = self.index.counts(leaf.bits)
        if counted != leaf.counts:
            message = f"leaf {key} has counts {leaf.counts} and records {counted}"
            raise ValueError(message)
        if leaf.order is not None and (
            len(leaf.order) != len(leaf.bits) or FrozenBitMap(leaf.order) != leaf.bits
        ):
            message = (
                f"leaf {key} has an order that is not a permutation of its records"
            )
            raise ValueError(message)

    def _kept(self, key: str, leaf: Leaf) -> Leaf:
        held = self.leaf(key)
        if held is None:
            return leaf
        fact = f"leaf {key}"
        _agree(fact, "counts", held.counts, leaf.counts)
        if held.bits is not None and leaf.bits is not None:
            _agree(fact, "records", held.bits, leaf.bits)
        if held.order is not None and leaf.order is not None:
            _agree(fact, "order", held.order, leaf.order)
        kept = held if held.detail() > leaf.detail() else leaf
        return kept.model_copy(update={"ms": max(held.ms, leaf.ms)})

    def put_leaf(self, key: str, read: Leaf) -> None:
        self._check_leaf(key, read)
        leaf = self._kept(key, read)
        self._db.execute(
            "INSERT OR REPLACE INTO leaves (key, search, parameters, status, total,"
            " display, bits, record_order, ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                key,
                leaf.search,
                _PARAMETERS.dump_json(leaf.parameters).decode(),
                leaf.status,
                leaf.counts.total,
                leaf.counts.display,
                None if leaf.bits is None else leaf.bits.serialize(),
                None if leaf.order is None else _ORDER.dump_json(leaf.order).decode(),
                leaf.ms,
            ),
        )

    def leaf(self, key: str) -> Leaf | None:
        row = self._db.execute(
            "SELECT search, parameters, status, total, display, bits, record_order,"
            " ms FROM leaves WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        return _LeafRow.model_validate(dict(row)).leaf()

    def _put_attribute(self, i: int, name: str, value: str | None) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO attributes (record, name, value) VALUES (?, ?, ?)",
            (i, name, value),
        )

    def attribute(self, i: int, name: str) -> str | Missing | None:
        row = self._db.execute(
            "SELECT value FROM attributes WHERE record = ? AND name = ?", (i, name)
        ).fetchone()
        if row is None:
            return Missing(what=f"attribute {name} of {i}")
        value: str | None = row[0]
        return value

    def _placing(self, i: int, organism: str, read: str) -> bool:
        held = self._organisms.get(i)
        if held == organism:
            return False
        transcript = self.index.record(i).transcript
        if held is not None:
            message = f"transcript {transcript} is in {held}, not {organism}"
            raise ValueError(message)
        if self.universe_read(organism):
            message = (
                f"universe of {organism} and {read} have other transcripts:"
                f" {transcript}"
            )
            raise ValueError(message)
        return True

    def _put_organism(self, i: int, organism: str, read: str) -> None:
        if not self._placing(i, organism, read):
            return
        self._db.execute("UPDATE records SET organism = ? WHERE idx = ?", (organism, i))
        self._place(i, organism)

    def _place(self, i: int, organism: str) -> None:
        self._organisms[i] = organism
        self._by_organism.setdefault(organism, []).append(i)

    def organism(self, i: int) -> str | None:
        return self._organisms.get(i)

    def transcripts_in(self, organism: str) -> FrozenBitMap | Missing:
        if not self.universe_read(organism):
            return Missing(what=f"record universe of {organism}")
        return FrozenBitMap(self._by_organism.get(organism, ()))

    def _check_targets(self, read: OrthologRead, relations: Sequence[Relation]) -> None:
        for relation in relations:
            self._placing(relation.target, read.target, f"ortholog read {read.name()}")

    def put_relations(self, read: OrthologRead, relations: Sequence[Relation]) -> None:
        self._check_targets(read, relations)
        key = read.key()
        if self.pair_read(read):
            held = self._db.execute(
                "SELECT gene, target FROM relations"
                " WHERE source = ? AND target_organism = ? AND syntenic = ?",
                key,
            ).fetchall()
            _agree(
                f"ortholog read {read.name()}",
                "rows",
                {(str(row[0]), int(row[1])) for row in held},
                {(relation.gene, relation.target) for relation in relations},
            )
            return
        if not self._db.in_transaction:
            self._db.execute("BEGIN")
        self._db.execute("SAVEPOINT relations")
        try:
            self._db.execute(
                "INSERT INTO ortholog_reads (source, target, syntenic)"
                " VALUES (?, ?, ?)",
                key,
            )
            self._db.executemany(
                "INSERT INTO relations"
                " (source, target_organism, syntenic, gene, target)"
                " VALUES (?, ?, ?, ?, ?)",
                [(*key, relation.gene, relation.target) for relation in relations],
            )
            for relation in relations:
                self._put_organism(
                    relation.target, read.target, f"ortholog read {read.name()}"
                )
        except BaseException:
            self._db.execute("ROLLBACK TO relations")
            raise
        finally:
            self._db.execute("RELEASE relations")

    def pair_read(self, read: OrthologRead) -> bool:
        marker = self._db.execute(
            "SELECT 1 FROM ortholog_reads"
            " WHERE source = ? AND target = ? AND syntenic = ?",
            read.key(),
        ).fetchone()
        return marker is not None

    def put_cut(self, read: OrthologRead) -> None:
        self._db.execute(
            "INSERT OR IGNORE INTO ortholog_cuts (source, target, syntenic)"
            " VALUES (?, ?, ?)",
            read.key(),
        )

    def cut(self, read: OrthologRead) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM ortholog_cuts WHERE source = ? AND target = ? AND syntenic = ?",
            read.key(),
        ).fetchone()
        return row is not None

    def relation(self, read: OrthologRead, gene: str) -> list[int] | None:
        key = read.key()
        if not self.pair_read(read):
            return None
        rows = self._db.execute(
            "SELECT target FROM relations WHERE source = ? AND target_organism = ?"
            " AND syntenic = ? AND gene = ? ORDER BY target",
            (*key, gene),
        ).fetchall()
        return [int(row[0]) for row in rows]

    def _check_universe(
        self, organisms: Sequence[str], records: Sequence[UniverseRecord]
    ) -> None:
        for record in records:
            if record.organism not in organisms:
                message = (
                    f"a universe of {list(organisms)} holds transcript"
                    f" {record.id.transcript} of {record.organism}"
                )
                raise ValueError(message)
        for organism in organisms:
            fact = f"universe of {organism}"
            read = {r.id.transcript for r in records if r.organism == organism}
            held = {
                self.index.record(i).transcript
                for i in self._by_organism.get(organism, ())
            }
            if self.universe_read(organism):
                _agree(fact, "transcripts", held, read)
            elif held - read:
                message = f"{fact} lacks held transcripts {sorted(held - read)}"
                raise ValueError(message)
        for record in records:
            i = self.index.index_of(record.id.transcript)
            if i is None:
                continue
            self._placing(i, record.organism, f"universe of {record.organism}")
            for name, value in record.attributes.items():
                stored = self.attribute(i, name)
                if not isinstance(stored, Missing):
                    what = f"{name} of {record.id.transcript}"
                    _agree(f"universe of {record.organism}", what, stored, value)

    def put_universe(
        self, organisms: Sequence[str], records: Sequence[UniverseRecord]
    ) -> None:
        self._check_universe(organisms, records)
        for record in records:
            i = self.index.add(record.id)
            self._put_organism(i, record.organism, f"universe of {record.organism}")
            for name, value in record.attributes.items():
                self._put_attribute(i, name, value)
        self._db.executemany(
            "INSERT OR IGNORE INTO universes (organism) VALUES (?)",
            [(organism,) for organism in organisms],
        )

    def universe_read(self, organism: str) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM universes WHERE organism = ?", (organism,)
        ).fetchone()
        return row is not None

    def put_alias_table(
        self, organism: str, aliases: Sequence[tuple[str, str]]
    ) -> None:
        read = frozenset(aliases)
        if self.alias_read(organism):
            held = self._db.execute(
                "SELECT alias, gene FROM aliases WHERE organism = ?", (organism,)
            ).fetchall()
            _agree(
                f"alias table of {organism}",
                "rows",
                frozenset((str(row[0]), str(row[1])) for row in held),
                read,
            )
            return
        self._db.executemany(
            "INSERT INTO aliases (organism, alias, gene) VALUES (?, ?, ?)",
            [(organism, alias, gene) for alias, gene in sorted(read)],
        )
        self._db.execute("INSERT INTO alias_reads (organism) VALUES (?)", (organism,))

    def alias_genes(self, alias: str) -> list[str]:
        rows = self._db.execute(
            "SELECT DISTINCT gene FROM aliases WHERE alias = ? COLLATE NOCASE"
            " ORDER BY gene",
            (alias,),
        ).fetchall()
        return [str(row[0]) for row in rows]

    def alias_read(self, organism: str) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM alias_reads WHERE organism = ?", (organism,)
        ).fetchone()
        return row is not None

    def site_organisms(self) -> frozenset[str]:
        rows = self._db.execute("SELECT organism FROM site_organisms").fetchall()
        return frozenset(str(row[0]) for row in rows)

    def put_site_organisms(self, organisms: Sequence[str]) -> None:
        held = self.site_organisms()
        if held:
            _agree("the site organisms", "members", held, frozenset(organisms))
            return
        self._db.executemany(
            "INSERT INTO site_organisms (organism) VALUES (?)",
            [(organism,) for organism in organisms],
        )

    def site_ids_read(self) -> bool:
        organisms = self.site_organisms()
        return bool(organisms) and all(
            self.alias_read(o) and self.universe_read(o) for o in organisms
        )

    def put_parameter_value(self, search: str, name: str, sent: str, read: str) -> None:
        held = self.parameter_value(search, name, sent)
        if held is not None:
            _agree(f"parameter {name} of {search} sent as {sent}", "reads", held, read)
            return
        self._db.execute(
            "INSERT INTO parameter_values (search, name, sent, read) VALUES (?, ?, ?, ?)",
            (search, name, sent, read),
        )

    def parameter_value(self, search: str, name: str, sent: str) -> str | None:
        row = self._db.execute(
            "SELECT read FROM parameter_values WHERE search = ? AND name = ? AND sent = ?",
            (search, name, sent),
        ).fetchone()
        return None if row is None else str(row[0])
