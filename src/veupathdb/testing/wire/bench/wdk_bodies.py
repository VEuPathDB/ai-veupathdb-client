from __future__ import annotations

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Json,
    TypeAdapter,
    model_validator,
)
from pydantic.alias_generators import to_camel

from veupathdb.domain import WDKRecordIdPart
from veupathdb.json_types import JSONValue
from veupathdb.testing.wire.bench.facts import Relation
from veupathdb.testing.wire.bench.records import Counts, RecordId
from veupathdb.testing.wire.bench.tree import Op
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


def _source_id(raw: JSONValue) -> str:
    return {part.name: part.value for part in _PARTS.validate_python(raw)}["source_id"]


class _Wdk(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra="ignore", frozen=True)


class _Plain(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


_DEFAULT_FILTER = WDKFilterValue(
    name="matched_transcript_filter_array", value={"values": ["Y"]}
)


class SentConfig(_Wdk):
    parameters: dict[str, str] = Field(default_factory=dict)
    filters: list[WDKFilterValue] = Field(default_factory=list)
    column_filters: dict[str, JSONValue] = Field(default_factory=dict)
    wdk_weight: int = 0

    @model_validator(mode="after")
    def _keyed_by_parameters(self) -> SentConfig:
        if any(sent != _DEFAULT_FILTER for sent in self.filters):
            message = f"a search config sends filters {self.filters}"
            raise ValueError(message)
        if self.column_filters:
            message = f"a search config sends column filters {self.column_filters}"
            raise ValueError(message)
        if self.wdk_weight:
            message = f"a search config sends weight {self.wdk_weight}"
            raise ValueError(message)
        return self


class StepCreate(_Wdk):
    search_name: str
    search_config: SentConfig


class ReportConfig(_Wdk):
    sorting: list[JSONValue] = Field(default_factory=list)


class ReportRequest(_Wdk):
    report_config: ReportConfig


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


class ReportAnswer(_Wdk):
    meta: ReportMeta
    records: list[ReportedRecord] = Field(default_factory=list)


class RecordRequest(_Wdk):
    tables: list[str] = Field(default_factory=list)


class OrthologRow(_Plain):
    ortho_gene_source_id: str
    organism: str
    is_syntenic: Literal["yes", "no"]

    def relation(self) -> Relation:
        return Relation(
            target_gene=self.ortho_gene_source_id,
            organism=self.organism,
            syntenic=self.is_syntenic == "yes",
        )


class OrthologTables(_Plain):
    orthologs: list[OrthologRow] = Field(alias="Orthologs")


class RecordAnswer(_Plain):
    gene: Annotated[str, BeforeValidator(_source_id)] = Field(validation_alias="id")
    tables: OrthologTables

    def relations(self) -> list[Relation]:
        return list(dict.fromkeys(row.relation() for row in self.tables.orthologs))


class StepTreeWrite(_Wdk):
    step_tree: WDKStepTree | None = None


class BooleanParameters(_Plain):
    bq_operator: Op


class OrthologParameters(_Plain):
    organism: Json[list[str]]
    is_syntenic: Literal["yes", "no"] = Field(alias="isSyntenic")


class _SearchParameter(_Wdk):
    name: str
    type: str


class _SearchData(_Wdk):
    parameters: list[_SearchParameter] = Field(default_factory=list)


class SearchDefinition(_Wdk):
    search_data: _SearchData

    def takes_a_step(self) -> bool:
        return any(
            parameter.type == "input-step" for parameter in self.search_data.parameters
        )
