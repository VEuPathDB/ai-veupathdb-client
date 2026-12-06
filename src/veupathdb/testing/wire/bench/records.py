from __future__ import annotations

from collections.abc import Callable, Iterable

from pydantic import BaseModel
from pyroaring import AbstractBitMap

from veupathdb.testing.wire.bench.collation import collated


class RecordId(BaseModel, frozen=True):
    gene: str
    transcript: str
    project: str

    def primary_key(self) -> tuple[str, str, str]:
        return self.gene, self.transcript, self.project


class Counts(BaseModel, frozen=True):
    total: int
    display: int


class RecordIndex:
    def __init__(
        self,
        records: Iterable[RecordId] = (),
        on_add: Callable[[int, RecordId], None] | None = None,
    ) -> None:
        self._records: list[RecordId] = []
        self._by_transcript: dict[str, int] = {}
        self._by_folded_transcript: dict[str, list[int]] = {}
        self._by_folded_gene: dict[str, list[int]] = {}
        for record in records:
            self._append(record)
        self._on_add = on_add

    def _append(self, record: RecordId) -> int:
        i = len(self._records)
        self._records.append(record)
        self._by_transcript[record.transcript] = i
        self._by_folded_transcript.setdefault(record.transcript.lower(), []).append(i)
        self._by_folded_gene.setdefault(record.gene.lower(), []).append(i)
        return i

    def add(self, record: RecordId) -> int:
        known = self._by_transcript.get(record.transcript)
        if known is not None:
            if self._records[known] != record:
                message = f"transcript {record.transcript} is already indexed"
                raise ValueError(message)
            return known
        i = self._append(record)
        if self._on_add is not None:
            self._on_add(i, record)
        return i

    def index_of(self, transcript: str) -> int | None:
        return self._by_transcript.get(transcript)

    def transcripts_named(self, name: str) -> list[int]:
        return list(self._by_folded_transcript.get(name.lower(), ()))

    def genes_named(self, name: str) -> frozenset[str]:
        held = self._by_folded_gene.get(name.lower(), ())
        return frozenset(self._records[i].gene for i in held)

    def transcripts_of(self, gene: str) -> list[int]:
        held = self._by_folded_gene.get(gene.lower(), ())
        return [i for i in held if self._records[i].gene == gene]

    def record(self, i: int) -> RecordId:
        return self._records[i]

    def genes(self, bits: AbstractBitMap) -> frozenset[str]:
        return frozenset(self._records[i].gene for i in bits)

    def primary_key_order(self, bits: AbstractBitMap) -> list[int] | None:
        held = list(bits)
        ranked = collated([self._records[i].primary_key() for i in held])
        return None if ranked is None else [held[at] for at in ranked]

    def counts(self, bits: AbstractBitMap) -> Counts:
        return Counts(total=len(bits), display=len(self.genes(bits)))
