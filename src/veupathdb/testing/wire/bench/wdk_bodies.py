from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, Json, TypeAdapter
from pydantic.alias_generators import to_camel

from veupathdb.domain import WDKRecordIdPart
from veupathdb.json_types import JSONValue
from veupathdb.testing.wire.bench.facts import Relation
from veupathdb.testing.wire.bench.records import Counts, RecordId
from veupathdb.testing.wire.bench.tree import Op
from veupathdb.wdk import WDKSearchConfig, WDKStepTree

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


class ReportConfig(_Wdk):
    sorting: list[JSONValue] = Field(default_factory=list)


class ReportRequest(_Wdk):
    report_config: ReportConfig


class SearchReportRequest(ReportRequest):
    search_config: WDKSearchConfig


class ReportMeta(_Wdk):
    total_count: int
    display_total_count: int
    response_count: int

    def counts(self) -> Counts:
        return Counts(total=self.total_count, display=self.display_total_count)

    def whole(self) -> bool:
        return self.response_count == self.total_count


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
