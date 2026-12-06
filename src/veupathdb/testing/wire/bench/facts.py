from __future__ import annotations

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
    project TEXT NOT NULL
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
CREATE TABLE IF NOT EXISTS relations (
    source TEXT NOT NULL,
    target_gene TEXT NOT NULL,
    organism TEXT NOT NULL,
    syntenic INTEGER NOT NULL,
    PRIMARY KEY (source, target_gene)
);
CREATE TABLE IF NOT EXISTS universes (
    organism TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS keyed (
    exchange_key TEXT PRIMARY KEY,
    sha TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS aliases (
    alias TEXT PRIMARY KEY,
    gene TEXT NOT NULL
);
"""

_READ_MARKER = ""
_PARAMETERS = TypeAdapter(dict[str, str])
_ORDER = TypeAdapter(list[int])


class Missing(BaseModel, frozen=True):
    what: str


class Relation(BaseModel, frozen=True):
    target_gene: str = Field(min_length=1)
    organism: str
    syntenic: bool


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
            "SELECT gene, transcript, project FROM records ORDER BY idx"
        ).fetchall()
        self.index = RecordIndex(
            (RecordId.model_validate(dict(row)) for row in rows),
            self._put_record,
        )

    @classmethod
    def open(cls, path: Path) -> FactStore:
        db = sqlite3.connect(path)
        db.row_factory = sqlite3.Row
        db.executescript(_SCHEMA)
        return cls(db)

    def commit(self) -> None:
        self._db.commit()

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

    def _kept(self, key: str, leaf: Leaf) -> bool:
        held = self.leaf(key)
        if held is None:
            return False
        if held.counts != leaf.counts:
            message = f"leaf {key} has counts {held.counts} and {leaf.counts}"
            raise ValueError(message)
        if held.bits is not None and leaf.bits is not None and held.bits != leaf.bits:
            message = f"leaf {key} has two whole reads with other records"
            raise ValueError(message)
        if (
            held.order is not None
            and leaf.order is not None
            and held.order != leaf.order
        ):
            message = f"leaf {key} has two whole reads in another order"
            raise ValueError(message)
        return held.detail() > leaf.detail()

    def put_leaf(self, key: str, leaf: Leaf) -> None:
        self._check_leaf(key, leaf)
        if self._kept(key, leaf):
            return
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

    def put_attribute(self, i: int, name: str, value: str | None) -> None:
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

    def put_relations(self, gene: str, relations: Sequence[Relation]) -> None:
        rows = [(gene, _READ_MARKER, _READ_MARKER, False)] + [
            (gene, relation.target_gene, relation.organism, relation.syntenic)
            for relation in relations
        ]
        if not self._db.in_transaction:
            self._db.execute("BEGIN")
        self._db.execute("SAVEPOINT relations")
        try:
            self._db.execute("DELETE FROM relations WHERE source = ?", (gene,))
            self._db.executemany(
                "INSERT INTO relations (source, target_gene, organism, syntenic)"
                " VALUES (?, ?, ?, ?)",
                rows,
            )
        except BaseException:
            self._db.execute("ROLLBACK TO relations")
            raise
        finally:
            self._db.execute("RELEASE relations")

    def relation(self, gene: str) -> list[Relation] | None:
        rows = self._db.execute(
            "SELECT target_gene, organism, syntenic FROM relations"
            " WHERE source = ? ORDER BY target_gene",
            (gene,),
        ).fetchall()
        if not rows:
            return None
        return [
            Relation.model_validate(dict(row))
            for row in rows
            if row["target_gene"] != _READ_MARKER
        ]

    def put_universe(self, organism: str) -> None:
        self._db.execute(
            "INSERT OR IGNORE INTO universes (organism) VALUES (?)", (organism,)
        )

    def universe_read(self, organism: str) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM universes WHERE organism = ?", (organism,)
        ).fetchone()
        return row is not None

    def put_keyed(self, exchange_key: str, sha: str) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO keyed (exchange_key, sha) VALUES (?, ?)",
            (exchange_key, sha),
        )

    def keyed(self, exchange_key: str) -> str | None:
        row = self._db.execute(
            "SELECT sha FROM keyed WHERE exchange_key = ?", (exchange_key,)
        ).fetchone()
        return None if row is None else str(row[0])

    def put_alias(self, alias: str, gene: str) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO aliases (alias, gene) VALUES (?, ?)", (alias, gene)
        )

    def alias(self, alias: str) -> str | None:
        row = self._db.execute(
            "SELECT gene FROM aliases WHERE alias = ?", (alias,)
        ).fetchone()
        return None if row is None else str(row[0])
