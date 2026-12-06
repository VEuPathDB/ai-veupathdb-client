from __future__ import annotations

from collections.abc import Collection
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Json,
    NonNegativeInt,
    TypeAdapter,
    model_validator,
)
from pydantic.alias_generators import to_camel

from veupathdb.domain import WDKRecordIdPart
from veupathdb.json_types import JSONValue
from veupathdb.testing.wire.bench.facts import UniverseRecord
from veupathdb.testing.wire.bench.leaf_key import leaf_key
from veupathdb.testing.wire.bench.records import Counts, RecordId
from veupathdb.testing.wire.bench.tree import (
    LeafNode,
    Op,
    ThresholdColumn,
    ThresholdNode,
)
from veupathdb.wdk import WDKFilterValue, WDKStepTree

_PARTS = TypeAdapter(list[WDKRecordIdPart])
_TRANSCRIPT_ID = {
    "gene_source_id": "gene",
    "source_id": "transcript",
    "project_id": "project",
}


def _named_parts(raw: JSONValue) -> dict[str, str]:
    return {
        _TRANSCRIPT_ID[part.name]: part.value
        for part in _PARTS.validate_python(raw)
        if part.name in _TRANSCRIPT_ID
    }


class _Wdk(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra="ignore", frozen=True)


class Sent(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra="forbid", frozen=True)


class _Plain(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class _ReadConfig(_Wdk):
    parameters: dict[str, str] = Field(default_factory=dict)


TRANSCRIPT = "transcript"
BOOLEAN = "boolean_question_"
RECORD_CLASS = "TranscriptRecordClasses_TranscriptRecordClass"
TRANSCRIPT_BOOLEAN = f"{BOOLEAN}{RECORD_CLASS}"
ORTHOLOGS = "GenesByOrthologs"
LEFT_INPUT = "bq_left_op_"
RIGHT_INPUT = "bq_right_op_"
GENE_RESULT = "gene_result"
STEP_INPUTS = (LEFT_INPUT, RIGHT_INPUT, GENE_RESULT)
StepKind = Literal["leaf", "combine", "orthologs", "transform"]


def is_step_input(name: str) -> bool:
    return name.startswith(STEP_INPUTS)


def search_kind(search: str, taking_a_step: Collection[str]) -> StepKind:
    if search == TRANSCRIPT_BOOLEAN:
        return "combine"
    if search == ORTHOLOGS:
        return "orthologs"
    if search.startswith(BOOLEAN) or search in taking_a_step:
        return "transform"
    return "leaf"


class ReadStep(_Wdk):
    id: int
    search_name: str
    search_config: _ReadConfig


class ReadStrategy(_Wdk):
    steps: dict[int, ReadStep] = Field(default_factory=dict)


DEFAULT_FILTER = WDKFilterValue(
    name="matched_transcript_filter_array", value={"values": ["Y"]}
)


class SentConfig(Sent):
    parameters: dict[str, str] = Field(default_factory=dict)
    filters: list[WDKFilterValue] = Field(default_factory=list)
    column_filters: dict[str, JSONValue] = Field(default_factory=dict)
    wdk_weight: int = 0

    @model_validator(mode="after")
    def _keyed_by_parameters(self) -> SentConfig:
        if any(sent != DEFAULT_FILTER for sent in self.filters):
            message = f"a search config sends filters {self.filters}"
            raise ValueError(message)
        if self.column_filters:
            message = f"a search config sends column filters {self.column_filters}"
            raise ValueError(message)
        if self.wdk_weight:
            message = f"a search config sends weight {self.wdk_weight}"
            raise ValueError(message)
        return self


class StepCreate(Sent):
    search_name: str
    search_config: SentConfig
    custom_name: str | None = None


class Pagination(Sent):
    offset: NonNegativeInt
    num_records: NonNegativeInt


class ReportConfig(Sent):
    attributes: list[str] = Field(default_factory=list)
    tables: list[str] = Field(default_factory=list)
    sorting: list[JSONValue] = Field(default_factory=list)
    pagination: Pagination | None = None

    def counts_only(self) -> bool:
        return self.pagination is not None and self.pagination.num_records == 0


class ViewFilter(Sent):
    name: str
    value: dict[str, JSONValue] = Field(default_factory=dict)
    disabled: bool = False


_REPRESENTATIVE = "representativeTranscriptOnly"


class ReportRequest(Sent):
    report_config: ReportConfig
    view_filters: list[ViewFilter] = Field(default_factory=list)

    def page(self) -> Pagination | None:
        pagination = self.report_config.pagination
        if pagination is None or pagination.num_records == 0:
            return None
        return pagination

    def representative_only(self) -> bool:
        return any(
            view.name == _REPRESENTATIVE and not view.disabled
            for view in self.view_filters
        )

    def unread_views(self) -> list[ViewFilter]:
        return [
            view
            for view in self.view_filters
            if not view.disabled and (view.name != _REPRESENTATIVE or view.value)
        ]

    def unserved(self) -> str | None:
        config = self.report_config
        if config.sorting:
            return "a report under its own sorting"
        if config.tables:
            return f"tables {config.tables}"
        unread = self.unread_views()
        if unread:
            return f"view filter {unread[0].name} with value {unread[0].value}"
        return None


class SearchReportRequest(ReportRequest):
    search_config: SentConfig


class ReportMeta(_Wdk):
    total_count: int
    display_total_count: int
    response_count: int
    view_total_count: int

    def counts(self) -> Counts:
        return Counts(total=self.total_count, display=self.display_total_count)

    def whole(self) -> bool:
        return self.response_count == self.total_count == self.view_total_count


class ReportedRecord(_Wdk):
    id: Annotated[RecordId, BeforeValidator(_named_parts)]
    attributes: dict[str, JSONValue] = Field(default_factory=dict)


class ReportAnswer(_Wdk):
    meta: ReportMeta
    records: list[ReportedRecord] = Field(default_factory=list)


_NULL = "N/A"
_CUT = 4000


class Tabular(BaseModel, frozen=True):
    header: list[str]
    rows: list[list[str | None]]


def tabular(body: bytes, width: int | None = None) -> Tabular:
    header, *lines = body.decode().splitlines()
    columns = header.split("\t")
    expected = len(columns) if width is None else width
    rows: list[list[str | None]] = []
    for line in [header, *lines]:
        values = line.split("\t")
        if len(values) != expected:
            message = (
                f"a tabular row has {len(values)} columns, not the {expected} asked for"
            )
            raise ValueError(message)
        rows.append([None if value == _NULL else value for value in values])
    return Tabular(header=columns, rows=rows[1:])


class TabularConfig(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra="forbid", frozen=True)

    attributes: list[str]
    include_header: Literal[True]
    attachment_type: Literal["text", "plain"]

    def rows(
        self, body: bytes, required: frozenset[str]
    ) -> list[dict[str, str | None]]:
        missing = sorted(required - set(self.attributes))
        if missing:
            message = f"a tabular report lacks columns {missing}"
            raise ValueError(message)
        return [
            dict(zip(self.attributes, row, strict=True))
            for row in tabular(body, len(self.attributes)).rows
        ]


class TabularRequest(_Wdk):
    report_config: TabularConfig


class SearchTabularRequest(TabularRequest):
    search_config: SentConfig


class _TabularRecord(_Plain):
    gene_source_id: str
    source_id: str
    project_id: str

    def record(self) -> RecordId:
        return RecordId(
            gene=self.gene_source_id, transcript=self.source_id, project=self.project_id
        )


class UniverseRow(_TabularRecord):
    organism: str

    def universe_record(self, values: dict[str, str | None]) -> UniverseRecord:
        return UniverseRecord(
            id=self.record(),
            organism=self.organism,
            attributes={
                name: value
                for name, value in values.items()
                if name not in _TabularRecord.model_fields
            },
        )


class PairRow(_TabularRecord):
    orthologs: str

    def cut(self) -> bool:
        return len(self.orthologs) == _CUT

    def genes(self) -> list[str]:
        return self.orthologs.split(",")


UNIVERSE_COLUMNS = frozenset(UniverseRow.model_fields)
PAIR_COLUMNS = frozenset(PairRow.model_fields)


class TableConfig(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra="forbid", frozen=True)

    tables: list[str]
    include_header: Literal[True]
    attachment_type: Literal["text", "plain"]


class SearchTableRequest(_Wdk):
    search_config: SentConfig
    report_config: TableConfig


ALIAS_TABLE = "Alias"
TRANSCRIPT_LENGTH = "transcript_length"
_ALIAS_COLUMNS = ("Gene ID", "Name/ID/Alias")


class AliasRow(BaseModel, frozen=True):
    gene: str | None
    alias: str | None


def alias_rows(body: bytes) -> list[AliasRow]:
    read = tabular(body)
    if tuple(read.header[: len(_ALIAS_COLUMNS)]) != _ALIAS_COLUMNS:
        message = f"an alias table read with columns {read.header}"
        raise ValueError(message)
    return [AliasRow(gene=row[0], alias=row[1]) for row in read.rows]


class _Term(_Plain):
    term: str


class VocabularyNode(_Plain):
    data: _Term
    children: list[VocabularyNode] = Field(default_factory=list)

    def leaves(self) -> list[str]:
        if not self.children:
            return [self.data.term]
        return [term for child in self.children for term in child.leaves()]


class _OrganismParameter(_Wdk):
    name: str
    vocabulary: VocabularyNode | list[JSONValue] | None = None


class _TaxonData(_Wdk):
    parameters: list[_OrganismParameter] = Field(default_factory=list)


class TaxonDefinition(_Wdk):
    search_data: _TaxonData

    def organisms(self) -> list[str] | None:
        for parameter in self.search_data.parameters:
            match parameter:
                case _OrganismParameter(
                    name="organism", vocabulary=VocabularyNode() as tree
                ):
                    return tree.leaves()
                case _:
                    pass
        return None


class TaxonParameters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    organism: Json[list[str]]


class StepTreeWrite(_Wdk):
    step_tree: WDKStepTree | None = None


class BooleanParameters(_Plain):
    bq_operator: Op


class OrthologParameters(_Plain):
    organism: Json[list[str]]
    is_syntenic: Literal["yes", "no"] = Field(alias="isSyntenic")


class _Bounded(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    organism: Json[list[str]]


class _TransmembraneParameters(_Bounded):
    min_tm: Decimal
    max_tm: Decimal

    def node(self, key: str, search: str) -> ThresholdNode:
        return ThresholdNode(
            key=key,
            search=search,
            organisms=frozenset(self.organism),
            column="tm_count",
            low=self.min_tm,
            high=self.max_tm,
        )


_EXON_COLUMNS: dict[str, ThresholdColumn] = {
    "Transcript": "exon_count",
    "Gene": "gene_exon_count",
}


class _ExonCountParameters(_Bounded):
    scope: Literal["Transcript", "Gene"]
    num_exons_gte: Decimal
    num_exons_lte: Decimal

    def node(self, key: str, search: str) -> ThresholdNode:
        return ThresholdNode(
            key=key,
            search=search,
            organisms=frozenset(self.organism),
            column=_EXON_COLUMNS[self.scope],
            low=self.num_exons_gte,
            high=self.num_exons_lte,
        )


_THRESHOLDS: dict[str, type[_TransmembraneParameters | _ExonCountParameters]] = {
    "GenesByTransmembraneDomains": _TransmembraneParameters,
    "GenesByExonCount": _ExonCountParameters,
}


def threshold_node(
    record_type: str, search: str, parameters: dict[str, str]
) -> ThresholdNode | None:
    shape = _THRESHOLDS.get(search)
    if shape is None:
        return None
    key = leaf_key(record_type, search, parameters)
    return shape.model_validate(parameters).node(key, search)


def search_node(
    record_type: str, search: str, parameters: dict[str, str]
) -> LeafNode | ThresholdNode:
    threshold = threshold_node(record_type, search, parameters)
    if threshold is None:
        return LeafNode(key=leaf_key(record_type, search, parameters))
    return threshold


class SearchParameter(_Wdk):
    name: str
    type: str


class SearchData(_Wdk):
    url_segment: str
    display_name: str | None = None
    short_display_name: str | None = None
    description: str | None = None
    parameters: tuple[SearchParameter, ...] = ()

    def takes_a_step(self) -> bool:
        return any(parameter.type == "input-step" for parameter in self.parameters)

    def parameter_type(self, name: str) -> str | None:
        typed = [one.type for one in self.parameters if one.name == name]
        return typed[0] if typed else None


class SearchDefinition(_Wdk):
    search_data: SearchData
