from __future__ import annotations

import re
from collections import Counter
from typing import Literal

from pydantic import BaseModel
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.evaluate import Answer, evaluate
from veupathdb.testing.wire.bench.facts import FactStore, Missing
from veupathdb.testing.wire.bench.from_recordings import (
    StepKind,
    StepReport,
    recorded_reports,
    search_definitions,
)
from veupathdb.testing.wire.bench.records import Counts
from veupathdb.testing.wire.bench.tree import LeafNode, Node, ThresholdNode
from veupathdb.testing.wire.bench.wdk_bodies import ReportAnswer
from veupathdb.testing.wire.store import WireStore

Kind = Literal["leaf_count", "step_count", "step_ids", "orthologs"]
Outcome = Literal["equal", "differs", "outside"]

_KEY = re.compile(r"\b[0-9a-f]{64}\b")
_NUMBER = re.compile(r"\b\d+\b")

_COUNT_KIND: dict[StepKind | None, Kind] = {
    "leaf": "leaf_count",
    "combine": "step_count",
    "orthologs": "orthologs",
    "transform": "step_count",
    None: "step_count",
}


class Verdict(BaseModel, frozen=True):
    cassette: str
    seq: int
    kind: Kind
    outcome: Outcome
    detail: str


class _Judged(BaseModel, frozen=True):
    outcome: Outcome
    detail: str


def _kinds(report: StepReport) -> list[Kind]:
    count = _COUNT_KIND[report.kind]
    if (
        (count == "leaf_count" and not isinstance(report.tree, ThresholdNode))
        or isinstance(report.answer, Missing)
        or not report.answer.meta.whole()
    ):
        return [count]
    return [count, "step_ids"]


def _counted(counts: Counts) -> str:
    return f"transcripts {counts.total}, genes {counts.display}"


def _counts(recorded: ReportAnswer, answer: Answer) -> _Judged:
    if recorded.meta.counts() == answer.counts:
        return _Judged(outcome="equal", detail=_counted(answer.counts))
    detail = (
        f"recorded {_counted(recorded.meta.counts())};"
        f" evaluated {_counted(answer.counts)}"
    )
    return _Judged(outcome="differs", detail=detail)


def _recorded_bits(recorded: ReportAnswer, facts: FactStore) -> FrozenBitMap:
    bits: list[int] = []
    for record in recorded.records:
        i = facts.index.index_of(record.id.transcript)
        if i is None:
            message = f"recorded transcript {record.id.transcript} is not indexed"
            raise ValueError(message)
        bits.append(i)
    return FrozenBitMap(bits)


def _ids(recorded: ReportAnswer, answer: Answer, facts: FactStore) -> _Judged:
    if answer.bits is None:
        message = "a step answer holds no record ids"
        raise ValueError(message)
    held = _recorded_bits(recorded, facts)
    if held == answer.bits:
        return _Judged(outcome="equal", detail=f"{len(held)} transcripts")
    detail = (
        f"{len(held - answer.bits)} recorded transcripts not evaluated,"
        f" {len(answer.bits - held)} evaluated transcripts not recorded"
    )
    return _Judged(outcome="differs", detail=detail)


def _judged(
    kind: Kind, recorded: ReportAnswer, answer: Answer, facts: FactStore
) -> _Judged:
    if kind == "step_ids":
        return _ids(recorded, answer, facts)
    return _counts(recorded, answer)


def _evaluated(
    report: StepReport, facts: FactStore
) -> tuple[ReportAnswer, Answer] | Missing:
    if isinstance(report.answer, Missing):
        return report.answer
    if isinstance(report.tree, Missing):
        return report.tree
    answer = _answer(report.tree, facts)
    if isinstance(answer, Missing):
        return answer
    return report.answer, answer


def _answer(tree: Node, facts: FactStore) -> Answer | Missing:
    answer = evaluate(tree, facts)
    match tree, answer:
        case LeafNode(key=key), Answer(bits=None):
            return Missing(what=f"ids of leaf {key}")
        case _:
            return answer


def _verdicts(cassette: str, report: StepReport, facts: FactStore) -> list[Verdict]:
    evaluated = _evaluated(report, facts)
    verdicts: list[Verdict] = []
    for kind in _kinds(report):
        if isinstance(evaluated, Missing):
            judged = _Judged(outcome="outside", detail=evaluated.what)
        else:
            judged = _judged(kind, *evaluated, facts)
        verdicts.append(
            Verdict(
                cassette=cassette,
                seq=report.seq,
                kind=kind,
                outcome=judged.outcome,
                detail=judged.detail,
            )
        )
    return verdicts


def reproduce(store: WireStore, site_host: str, facts: FactStore) -> list[Verdict]:
    definitions = search_definitions(store, site_host)
    verdicts: list[Verdict] = []
    for cassette in store.cassettes():
        for report in recorded_reports(store, cassette, site_host, definitions):
            verdicts.extend(_verdicts(cassette.header.cassette, report, facts))
    return verdicts


def _reason(detail: str) -> str:
    return _NUMBER.sub("<n>", _KEY.sub("<key>", detail))


def summary(verdicts: list[Verdict]) -> list[str]:
    totals = Counter((verdict.kind, verdict.outcome) for verdict in verdicts)
    outside = [verdict for verdict in verdicts if verdict.outcome == "outside"]
    reasons = Counter((verdict.kind, _reason(verdict.detail)) for verdict in outside)
    details = Counter(verdict.detail for verdict in outside)
    lines = [f"{kind} {outcome} {n}" for (kind, outcome), n in sorted(totals.items())]
    lines += [
        f"differs {verdict.cassette} {verdict.seq} {verdict.kind} {verdict.detail}"
        for verdict in verdicts
        if verdict.outcome == "differs"
    ]
    lines += [
        f"outside {kind} {n} {reason}" for (kind, reason), n in reasons.most_common()
    ]
    lines += [f"outside {n} {detail}" for detail, n in details.most_common()]
    return lines
