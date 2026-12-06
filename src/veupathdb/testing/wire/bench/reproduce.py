from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterator
from typing import Literal

from pydantic import BaseModel
from pyroaring import FrozenBitMap

from veupathdb.testing.wire.bench.evaluate import Answer, evaluate, page
from veupathdb.testing.wire.bench.facts import FactStore, Missing, MissingKind
from veupathdb.testing.wire.bench.from_recordings import (
    StepKind,
    StepReport,
    recorded_reports,
    search_definitions,
    searched_reports,
)
from veupathdb.testing.wire.bench.records import Counts
from veupathdb.testing.wire.bench.tree import (
    CombineNode,
    LeafNode,
    Node,
    OrthologNode,
    ThresholdNode,
)
from veupathdb.testing.wire.bench.wdk_bodies import Pagination, ReportAnswer
from veupathdb.testing.wire.store import WireStore

Kind = Literal["leaf_count", "step_count", "step_ids", "orthologs", "page"]
Outcome = Literal["equal", "differs", "outside"]

_KEY = re.compile(r"\b[0-9a-f]{64}\b")
_NUMBER = re.compile(r"\b\d+\b")

COMPUTED_ORDER = Missing(
    what="record order of the answer", kind=MissingKind.COMPUTED_ORDER
)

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
    miss: MissingKind | None = None


class _Judged(BaseModel, frozen=True):
    outcome: Outcome
    detail: str
    miss: MissingKind | None = None


def _outside(missing: Missing) -> _Judged:
    return _Judged(outcome="outside", detail=missing.what, miss=missing.kind)


class EvaluatedReport(BaseModel, frozen=True):
    cassette: str
    report: StepReport
    evaluated: tuple[ReportAnswer, Answer] | Missing


def _kinds(report: StepReport) -> list[Kind]:
    count = _COUNT_KIND[report.kind]
    if report.paged() is not None:
        return [count, "page"]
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


def recorded_ids(recorded: ReportAnswer, facts: FactStore) -> list[int]:
    ids: list[int] = []
    for record in recorded.records:
        i = facts.index.index_of(record.id.transcript)
        if i is None:
            message = f"recorded transcript {record.id.transcript} is not indexed"
            raise ValueError(message)
        ids.append(i)
    return ids


def _ids(recorded: ReportAnswer, answer: Answer, facts: FactStore) -> _Judged:
    if answer.bits is None:
        message = "a step answer holds no record ids"
        raise ValueError(message)
    held = FrozenBitMap(recorded_ids(recorded, facts))
    if held == answer.bits:
        return _Judged(outcome="equal", detail=f"{len(held)} transcripts")
    detail = (
        f"{len(held - answer.bits)} recorded transcripts not evaluated,"
        f" {len(answer.bits - held)} evaluated transcripts not recorded"
    )
    return _Judged(outcome="differs", detail=detail)


def computed(node: Node | Missing) -> bool:
    match node:
        case CombineNode() | OrthologNode():
            return True
        case _:
            return False


def _unordered(node: Node | Missing) -> Missing:
    match node:
        case CombineNode() | OrthologNode():
            return COMPUTED_ORDER
        case LeafNode(key=key):
            return Missing(what=f"record order of leaf {key}")
        case _:
            return Missing(what="record order of the answer")


def page_of(
    report: StepReport, answer: Answer, window: Pagination
) -> list[int] | Missing:
    request = report.request
    if request.report_config.sorting:
        return Missing(what="a page read under its own sorting")
    representative = request.representative_only()
    if answer.order is None and not representative:
        return _unordered(report.tree)
    return page(
        answer, window.offset, window.num_records, representative_only=representative
    )


def _page(
    report: StepReport, recorded: ReportAnswer, answer: Answer, facts: FactStore
) -> _Judged:
    paged = report.paged()
    if paged is None:
        message = f"report {report.seq} reads no page"
        raise ValueError(message)
    held = page_of(report, answer, paged)
    if isinstance(held, Missing):
        return _outside(held)
    read = recorded_ids(recorded, facts)
    if held == read:
        return _Judged(
            outcome="equal", detail=f"page of {len(read)} at offset {paged.offset}"
        )
    detail = (
        f"recorded page of {len(read)} at offset {paged.offset}"
        f" differs from the evaluated page of {len(held)}"
    )
    return _Judged(outcome="differs", detail=detail)


def _judged(
    kind: Kind,
    report: StepReport,
    evaluated: tuple[ReportAnswer, Answer],
    facts: FactStore,
) -> _Judged:
    recorded, answer = evaluated
    match kind:
        case "step_ids":
            return _ids(recorded, answer, facts)
        case "page":
            return _page(report, recorded, answer, facts)
        case _:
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


def verdicts_of(one: EvaluatedReport, facts: FactStore) -> list[Verdict]:
    evaluated = one.evaluated
    verdicts: list[Verdict] = []
    for kind in _kinds(one.report):
        if isinstance(evaluated, Missing):
            judged = _outside(evaluated)
        else:
            judged = _judged(kind, one.report, evaluated, facts)
        verdicts.append(
            Verdict(
                cassette=one.cassette,
                seq=one.report.seq,
                kind=kind,
                outcome=judged.outcome,
                detail=judged.detail,
                miss=judged.miss,
            )
        )
    return verdicts


def evaluated_reports(
    store: WireStore, site_host: str, facts: FactStore
) -> Iterator[EvaluatedReport]:
    definitions = search_definitions(store, site_host)
    for cassette in store.cassettes():
        reports = [
            *recorded_reports(store, cassette, site_host, definitions),
            *searched_reports(store, cassette, site_host),
        ]
        for report in sorted(reports, key=lambda report: report.seq):
            yield EvaluatedReport(
                cassette=cassette.header.cassette,
                report=report,
                evaluated=_evaluated(report, facts),
            )


def reproduce(store: WireStore, site_host: str, facts: FactStore) -> list[Verdict]:
    return [
        verdict
        for one in evaluated_reports(store, site_host, facts)
        for verdict in verdicts_of(one, facts)
    ]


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
