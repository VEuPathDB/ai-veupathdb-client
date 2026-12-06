from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.evaluate import Answer, unread_pair
from veupathdb.testing.wire.bench.facts import (
    FactStore,
    Missing,
    MissingKind,
    OrthologRead,
)
from veupathdb.testing.wire.bench.fill import FILL_LEFT, FillLeft
from veupathdb.testing.wire.bench.plan import Plan
from veupathdb.testing.wire.bench.reproduce import (
    EvaluatedReport,
    Verdict,
    computed,
    evaluated_reports,
    page_of,
    recorded_ids,
    summary,
    verdicts_of,
)
from veupathdb.testing.wire.bench.wdk_bodies import Pagination, ReportAnswer
from veupathdb.testing.wire.store import WireStore

_RULE = "of computed nodes by gene_source_id, source_id, project_id ascending"
_NAMED = 5

Read = Literal["whole reads", "pages"]
Evidence = Literal["match", "mismatch", "uninformative"]


class OrderTally(BaseModel, frozen=True):
    read: Read
    match: int = 0
    mismatch: int = 0
    uninformative: int = 0

    def line(self) -> str:
        return (
            f"order of {self.read} {_RULE}: {self.match} match,"
            f" {self.mismatch} mismatch, {self.uninformative} uninformative"
        )


class Returned(BaseModel, frozen=True):
    back: int
    genes: int


class SelfPair(BaseModel, frozen=True):
    read: OrthologRead
    answer: Returned | Missing

    def line(self) -> str:
        if isinstance(self.answer, Missing):
            return f"orthology {self.read.name()}: outside, {self.answer.what}"
        return (
            f"orthology {self.read.name()}: the input gene comes back for"
            f" {self.answer.back} of {self.answer.genes} input genes"
        )


class PilotReport(BaseModel, frozen=True):
    verdicts: list[Verdict]
    order: list[OrderTally]
    self_pairs: list[SelfPair]
    lacking: list[str]
    left: FillLeft | None

    def _left_lines(self) -> list[str]:
        if self.left is None:
            return []
        return [
            f"fill-left remaining: {', '.join(self.left.remaining) or 'nothing'}",
            f"fill-left possible leftovers: {', '.join(self.left.possible) or 'none'}",
        ]

    def _fill_problems(self) -> list[str]:
        problems: list[str] = []
        if self.lacking:
            more = ", ..." if len(self.lacking) > _NAMED else ""
            named = ", ".join(self.lacking[:_NAMED])
            problems.append(
                f"the filled store lacks {len(self.lacking)} planned cassettes:"
                f" {named}{more}"
            )
        if self.left is None:
            problems.append(f"{FILL_LEFT} is absent")
            return problems
        if self.left.remaining:
            problems.append(f"the fill left {len(self.left.remaining)} on the account")
        if self.left.possible:
            problems.append(
                f"the fill left {len(self.left.possible)} possible leftovers"
            )
        return problems

    def problems(self) -> list[str]:
        differ = sum(verdict.outcome == "differs" for verdict in self.verdicts)
        outside = sum(
            verdict.outcome == "outside" and verdict.miss != MissingKind.COMPUTED_ORDER
            for verdict in self.verdicts
        )
        return [
            *(["no verdict was judged"] if not self.verdicts else []),
            *([f"{differ} verdicts differ"] if differ else []),
            *([f"{outside} verdicts are outside"] if outside else []),
            *self._fill_problems(),
            *(
                f"the self pair {pair.read.name()} has no measured answer:"
                f" {pair.answer.what}"
                for pair in self.self_pairs
                if isinstance(pair.answer, Missing)
            ),
        ]

    def lines(self) -> list[str]:
        problems = self.problems()
        verdict = (
            f"pilot not clean: {'; '.join(problems)}" if problems else "pilot clean"
        )
        return [
            *summary(self.verdicts),
            *(tally.line() for tally in self.order),
            *(pair.line() for pair in self.self_pairs),
            *self._left_lines(),
            verdict,
        ]


def _by_primary_key(bits: Sequence[int], facts: FactStore) -> Answer:
    def key(i: int) -> tuple[str, str, str]:
        record = facts.index.record(i)
        return record.gene, record.transcript, record.project

    held = FrozenBitMap(bits)
    return Answer(
        bits=held, counts=facts.index.counts(held), order=sorted(held, key=key)
    )


def _basis(
    one: EvaluatedReport, recorded: ReportAnswer, facts: FactStore
) -> tuple[Read, Pagination, list[int]] | None:
    paged = one.report.paged()
    if paged is not None:
        if isinstance(one.evaluated, Missing) or one.evaluated[1].bits is None:
            return None
        return "pages", paged, list(one.evaluated[1].bits)
    if not recorded.meta.whole():
        return None
    read = recorded_ids(recorded, facts)
    whole = Pagination.model_validate({"offset": 0, "numRecords": len(read)})
    return "whole reads", whole, read


def _evidence(one: EvaluatedReport, facts: FactStore) -> tuple[Read, Evidence] | None:
    recorded = one.report.answer
    if isinstance(recorded, Missing) or not computed(one.report.tree):
        return None
    basis = _basis(one, recorded, facts)
    if basis is None:
        return None
    read, window, bits = basis
    held = page_of(one.report, _by_primary_key(bits, facts), window)
    if isinstance(held, Missing):
        return None
    recorded_order = recorded_ids(recorded, facts)
    least = 1 if read == "pages" else 2
    if len(recorded_order) < least:
        return read, "uninformative"
    return read, "match" if held == recorded_order else "mismatch"


def _tallies(evidence: list[tuple[Read, Evidence]]) -> list[OrderTally]:
    reads: tuple[Read, ...] = ("whole reads", "pages")
    tallies: list[OrderTally] = []
    for read in reads:
        found = [kind for seen, kind in evidence if seen == read]
        tallies.append(
            OrderTally(
                read=read,
                match=found.count("match"),
                mismatch=found.count("mismatch"),
                uninformative=found.count("uninformative"),
            )
        )
    return tallies


def _returned(read: OrthologRead, facts: FactStore) -> Returned | Missing:
    universe = facts.transcripts_in(read.source)
    if isinstance(universe, Missing):
        return universe
    if not facts.pair_read(read):
        return unread_pair(read, facts)
    genes = facts.index.genes(universe)
    if not genes:
        return Missing(what=f"record universe of {read.source} holds no genes")
    back = 0
    for gene in genes:
        targets = facts.relation(read, gene)
        if targets is None:
            message = f"ortholog read {read.name()} lost its read marker"
            raise ValueError(message)
        back += gene in facts.index.genes(FrozenBitMap(targets))
    return Returned(back=back, genes=len(genes))


def _self_pairs(organisms: Sequence[str], facts: FactStore) -> list[SelfPair]:
    reads = [
        OrthologRead(source=organism, target=organism, syntenic=syntenic)
        for organism in organisms
        for syntenic in (True, False)
    ]
    return [SelfPair(read=read, answer=_returned(read, facts)) for read in reads]


def _left(store: WireStore) -> FillLeft | None:
    path = store.root / FILL_LEFT
    return FillLeft.model_validate_json(path.read_text()) if path.is_file() else None


def pilot_check(
    store: WireStore, plan: Plan, site_host: str, facts: FactStore
) -> PilotReport:
    verdicts: list[Verdict] = []
    evidence: list[tuple[Read, Evidence]] = []
    for one in evaluated_reports(store, site_host, facts):
        verdicts.extend(verdicts_of(one, facts))
        seen = _evidence(one, facts)
        if seen is not None:
            evidence.append(seen)
    filled = set(store.cassette_ids())
    return PilotReport(
        verdicts=verdicts,
        order=_tallies(evidence),
        self_pairs=_self_pairs(plan.inputs.organisms, facts),
        lacking=[
            cassette.header.cassette
            for cassette in plan.cassettes
            if cassette.header.cassette not in filled
        ],
        left=_left(store),
    )
