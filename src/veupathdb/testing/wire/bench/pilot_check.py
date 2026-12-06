from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.evaluate import UNORDERED, unread_pair
from veupathdb.testing.wire.bench.facts import FactStore, Missing, OrthologRead
from veupathdb.testing.wire.bench.fill import FILL_LEFT, FillLeft
from veupathdb.testing.wire.bench.records import RecordId
from veupathdb.testing.wire.bench.reproduce import (
    EvaluatedReport,
    Verdict,
    evaluated_reports,
    recorded_ids,
    reproduce,
    summary,
)
from veupathdb.testing.wire.store import WireStore

_PRIMARY_KEY = "gene_source_id, source_id, project_id"


class PageRule(BaseModel, frozen=True):
    compared: int
    matched: int

    def line(self) -> str:
        return (
            f"page order {_PRIMARY_KEY} ascending: {self.matched} of"
            f" {self.compared} recorded pages of computed nodes match"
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
    page_rule: PageRule
    self_pairs: list[SelfPair]
    left: FillLeft | None

    def _left_lines(self) -> list[str]:
        if self.left is None:
            return []
        return [
            f"fill-left remaining: {', '.join(self.left.remaining) or 'nothing'}",
            f"fill-left possible leftovers: {', '.join(self.left.possible) or 'none'}",
        ]

    def problems(self) -> list[str]:
        differ = sum(verdict.outcome == "differs" for verdict in self.verdicts)
        outside = sum(
            verdict.outcome == "outside"
            and (verdict.kind, verdict.detail) != ("page", UNORDERED.what)
            for verdict in self.verdicts
        )
        problems = [
            *(["no verdict was judged"] if not self.verdicts else []),
            *([f"{differ} verdicts differ"] if differ else []),
            *([f"{outside} verdicts are outside"] if outside else []),
            *(
                f"the self pair {pair.read.name()} has no measured answer"
                for pair in self.self_pairs
                if isinstance(pair.answer, Missing)
            ),
        ]
        if self.left is not None and self.left.remaining:
            problems.append(f"the fill left {len(self.left.remaining)} on the account")
        if self.left is not None and self.left.possible:
            problems.append(
                f"the fill left {len(self.left.possible)} possible leftovers"
            )
        return problems

    def lines(self) -> list[str]:
        problems = self.problems()
        verdict = (
            f"pilot not clean: {'; '.join(problems)}" if problems else "pilot clean"
        )
        return [
            *summary(self.verdicts),
            self.page_rule.line(),
            *(pair.line() for pair in self.self_pairs),
            *self._left_lines(),
            verdict,
        ]


def _primary_key(record: RecordId) -> tuple[str, str, str]:
    return record.gene, record.transcript, record.project


def _page_matches(one: EvaluatedReport, facts: FactStore) -> bool | None:
    paged = one.report.paged()
    request = one.report.request
    if (
        paged is None
        or isinstance(one.evaluated, Missing)
        or request.report_config.sorting
        or request.representative_only()
    ):
        return None
    recorded, answer = one.evaluated
    if answer.order is not None or answer.bits is None:
        return None
    ordered = sorted(answer.bits, key=lambda i: _primary_key(facts.index.record(i)))
    held = ordered[paged.offset : paged.offset + paged.num_records]
    return held == recorded_ids(recorded, facts)


def _page_rule(store: WireStore, site_host: str, facts: FactStore) -> PageRule:
    matches = [
        _page_matches(one, facts) for one in evaluated_reports(store, site_host, facts)
    ]
    compared = [match for match in matches if match is not None]
    return PageRule(compared=len(compared), matched=sum(compared))


def _returned(
    read: OrthologRead, universe: FrozenBitMap, facts: FactStore
) -> Returned | Missing:
    genes = facts.index.genes(universe)
    back = 0
    for gene in sorted(genes):
        targets = facts.relation(read, gene)
        if targets is None:
            return unread_pair(read, facts)
        back += gene in facts.index.genes(FrozenBitMap(targets))
    return Returned(back=back, genes=len(genes))


def _self_pairs(facts: FactStore) -> list[SelfPair]:
    pairs: list[SelfPair] = []
    for organism in facts.universes():
        universe = facts.transcripts_in(organism)
        for syntenic in (True, False):
            read = OrthologRead(source=organism, target=organism, syntenic=syntenic)
            answer = (
                universe
                if isinstance(universe, Missing)
                else _returned(read, universe, facts)
            )
            pairs.append(SelfPair(read=read, answer=answer))
    return pairs


def _left(root: Path) -> FillLeft | None:
    path = root / FILL_LEFT
    return FillLeft.model_validate_json(path.read_text()) if path.is_file() else None


def pilot_check(store: WireStore, site_host: str, facts: FactStore) -> PilotReport:
    return PilotReport(
        verdicts=reproduce(store, site_host, facts),
        page_rule=_page_rule(store, site_host, facts),
        self_pairs=_self_pairs(facts),
        left=_left(store.root),
    )
