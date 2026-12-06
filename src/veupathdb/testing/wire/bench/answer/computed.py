from __future__ import annotations

from collections.abc import Collection
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic.alias_generators import to_camel
from pyroaring import FrozenBitMap

from veupathdb.json_types import JSONValue
from veupathdb.testing.wire.bench.answer.model import (
    Answered,
    AnswerRequest,
    CaseState,
    Miss,
    Sized,
)
from veupathdb.testing.wire.bench.evaluate import (
    Answer,
    evaluate,
    latency_ms,
    page,
)
from veupathdb.testing.wire.bench.facts import FactStore, Missing
from veupathdb.testing.wire.bench.inventory import Shape
from veupathdb.testing.wire.bench.records import RecordId
from veupathdb.testing.wire.bench.snapshot import Snapshot
from veupathdb.testing.wire.bench.tree import Node, column_value
from veupathdb.testing.wire.bench.wdk_bodies import (
    TRANSCRIPT,
    TRANSCRIPT_LENGTH,
    ReportConfig,
    ReportRequest,
    SearchReportRequest,
)

_SEARCH_REPORT = Shape(
    method="POST", template="/record-types/{rt}/searches/{s}/reports/standard"
)
_STEP_REPORT = Shape(method="POST", template="/users/{u}/steps/{id}/reports/standard")
_TRANSCRIPT_CLASS = "TranscriptRecordClasses.TranscriptRecordClass"
_EVERY_RECORD = -1
_CONTENT_TYPE = "application/json"
_SET_COOKIES = ("wdk_check_auth",)


class _Out(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, validate_by_name=True, frozen=True
    )


class _IdPart(_Out):
    name: str
    value: str


class _Record(_Out):
    tables: dict[str, JSONValue] = Field(default_factory=dict)
    display_name: str
    record_class_name: str = _TRANSCRIPT_CLASS
    attributes: dict[str, str | None]
    id: list[_IdPart]
    table_errors: list[str] = Field(default_factory=list)


class _Window(_Out):
    offset: int
    num_records: int


class _Meta(_Out):
    display_view_total_count: int
    tables: list[str]
    pagination: _Window
    cache_previously_existed: bool = True
    view_total_count: int
    sorting: list[JSONValue]
    record_class_name: str
    response_count: int
    attributes: list[str]
    total_count: int
    display_total_count: int


class _Report(_Out):
    records: list[_Record]
    meta: _Meta


class _Shown(BaseModel, frozen=True):
    total: int
    display: int
    view: int
    display_view: int
    order: list[int] | Missing


def _representative(sent: ReportRequest) -> bool | Miss:
    unserved = sent.unserved()
    if unserved is not None:
        return Miss(reason=unserved)
    return sent.representative_only()


def _length(i: int, facts: FactStore) -> Decimal | Missing:
    held = facts.attribute(i, TRANSCRIPT_LENGTH)
    if isinstance(held, Missing):
        return held
    value = column_value(held)
    if value is None:
        return Missing(
            what=f"{TRANSCRIPT_LENGTH} of {facts.index.record(i).transcript}"
        )
    return value


def _longest(gene: str, held: list[int], facts: FactStore) -> int | Missing:
    lengths: dict[int, Decimal] = {}
    for i in held:
        length = _length(i, facts)
        if isinstance(length, Missing):
            return length
        lengths[i] = length
    top = max(lengths.values())
    tied = [i for i in held if lengths[i] == top]
    ranked = facts.index.primary_key_order(FrozenBitMap(tied))
    if ranked is None:
        return Missing(
            what=f"the longest transcript of {gene} under the site collation"
        )
    return ranked[0]


def _representatives(bits: FrozenBitMap, facts: FactStore) -> FrozenBitMap | Missing:
    by_gene: dict[str, list[int]] = {}
    for i in bits:
        by_gene.setdefault(facts.index.record(i).gene, []).append(i)
    kept: list[int] = []
    for gene, held in by_gene.items():
        longest = _longest(gene, held, facts)
        if isinstance(longest, Missing):
            return longest
        kept.append(longest)
    return FrozenBitMap(kept)


def _shown(
    node: Node, answer: Answer, config: ReportConfig, facts: FactStore, *, view: bool
) -> _Shown | Miss:
    order = answer.order
    counts = answer.counts
    if not view:
        return _Shown(
            total=counts.total,
            display=counts.display,
            view=counts.total,
            display_view=counts.display,
            order=order,
        )
    if config.counts_only():
        return _Shown(
            total=counts.total,
            display=counts.display,
            view=counts.display,
            display_view=counts.display,
            order=order,
        )
    if answer.bits is None:
        return Miss(reason="records of the answer for the view")
    kept = _representatives(answer.bits, facts)
    if isinstance(kept, Missing):
        return Miss(reason=kept.what)
    return _Shown(
        total=counts.total,
        display=counts.display,
        view=len(kept),
        display_view=len(facts.index.genes(kept)),
        order=order if isinstance(order, Missing) else [i for i in order if i in kept],
    )


def _attribute(
    i: int, record: RecordId, name: str, facts: FactStore, admitted: Collection[str]
) -> str | Missing | None:
    match name:
        case "primary_key" | "gene_source_id":
            return record.gene
        case "source_id":
            return record.transcript
        case "project_id":
            return record.project
        case _ if name in admitted:
            return facts.attribute(i, name)
        case _:
            return Missing(
                what=f"attribute {name} is not yet shown equal to standard reports"
            )


def _record(
    i: int, names: list[str], facts: FactStore, admitted: Collection[str]
) -> _Record | Missing:
    record = facts.index.record(i)
    attributes: dict[str, str | None] = {}
    for name in names:
        value = _attribute(i, record, name, facts, admitted)
        if isinstance(value, Missing):
            return value
        attributes[name] = value
    return _Record(
        display_name=record.gene,
        attributes=attributes,
        id=[
            _IdPart(name="gene_source_id", value=record.gene),
            _IdPart(name="source_id", value=record.transcript),
            _IdPart(name="project_id", value=record.project),
        ],
    )


def _picked(shown: _Shown, config: ReportConfig) -> list[int] | Missing:
    window = config.pagination
    if config.counts_only():
        return []
    if isinstance(shown.order, Missing) or window is None:
        return shown.order
    return page(shown.order, window.offset, window.num_records)


def _window(config: ReportConfig) -> _Window:
    window = config.pagination
    if window is None:
        return _Window(offset=0, num_records=_EVERY_RECORD)
    return _Window(offset=window.offset, num_records=window.num_records)


def _report(
    shown: _Shown, config: ReportConfig, facts: FactStore, admitted: Collection[str]
) -> _Report | Miss:
    picked = _picked(shown, config)
    if isinstance(picked, Missing):
        return Miss(reason=picked.what)
    records: list[_Record] = []
    for i in picked:
        record = _record(i, config.attributes, facts, admitted)
        if isinstance(record, Missing):
            return Miss(reason=record.what)
        records.append(record)
    return _Report(
        records=records,
        meta=_Meta(
            display_view_total_count=shown.display_view,
            tables=config.tables,
            pagination=_window(config),
            view_total_count=shown.view,
            sorting=config.sorting,
            record_class_name=TRANSCRIPT,
            response_count=len(records),
            attributes=config.attributes,
            total_count=shown.total,
            display_total_count=shown.display,
        ),
    )


def _served(node: Node, sent: ReportRequest, snapshot: Snapshot) -> Answered | Miss:
    facts = snapshot.facts
    view = _representative(sent)
    if isinstance(view, Miss):
        return view
    answer = evaluate(node, facts)
    if isinstance(answer, Missing):
        return Miss(reason=answer.what)
    shown = _shown(node, answer, sent.report_config, facts, view=view)
    if isinstance(shown, Miss):
        return shown
    report = _report(shown, sent.report_config, facts, snapshot.manifest.admitted)
    if isinstance(report, Miss):
        return report
    return Answered(
        status=200,
        body=report.model_dump_json(by_alias=True).encode(),
        content_type=_CONTENT_TYPE,
        set_cookies=_SET_COOKIES,
        latency_ms=latency_ms(node, facts),
    )


def _unread(error: ValidationError) -> Miss:
    first = error.errors(include_url=False)[0]
    return Miss(reason=f"an unread report request: {first['loc']} {first['msg']}")


def _searched(
    request: AnswerRequest, case: CaseState, snapshot: Snapshot
) -> Answered | Miss:
    slots = request.slots()
    record_type, search = slots["{rt}"], slots["{s}"]
    if record_type != TRANSCRIPT:
        return Miss(reason=f"record type {record_type}")
    try:
        sent = SearchReportRequest.model_validate_json(request.body)
        node = case.search_node(record_type, search, sent.search_config.parameters)
    except ValidationError as error:
        return _unread(error)
    if isinstance(node, Miss):
        return node
    return _served(node, sent, snapshot)


def _stepped(
    request: AnswerRequest, case: CaseState, snapshot: Snapshot
) -> Answered | Miss:
    step_id = int(request.slots()["{id}"])
    tree = case.node(step_id)
    if isinstance(tree, Miss):
        return tree
    try:
        sent = ReportRequest.model_validate_json(request.body)
    except ValidationError as error:
        return _unread(error)
    served = _served(tree, sent, snapshot)
    if isinstance(served, Answered):
        case.reported(step_id)
    return served


def answer(
    request: AnswerRequest, case: CaseState, snapshot: Snapshot
) -> Answered | Miss:
    shape = request.shape()
    if shape == _SEARCH_REPORT:
        return _searched(request, case, snapshot)
    if shape == _STEP_REPORT:
        return _stepped(request, case, snapshot)
    return Miss(
        reason=f"the computed family does not answer {shape.method} {shape.template}"
    )


def fed(request: AnswerRequest, case: CaseState) -> None:
    if request.shape() == _STEP_REPORT:
        case.reported(int(request.slots()["{id}"]))


def estimated_size(step_id: int, case: CaseState, snapshot: Snapshot) -> Sized | Miss:
    tree = case.node(step_id)
    if isinstance(tree, Miss):
        return tree
    answer = evaluate(tree, snapshot.facts)
    if isinstance(answer, Missing):
        return Miss(reason=answer.what)
    return Sized(
        size=answer.counts.display, latency_ms=latency_ms(tree, snapshot.facts)
    )
