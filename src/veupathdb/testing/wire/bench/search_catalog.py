from __future__ import annotations

import gzip
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from veupathdb.testing.wire.bench.wdk_bodies import TRANSCRIPT


class SearchCatalog(BaseModel):
    model_config = ConfigDict(frozen=True)

    parameters: dict[str, list[str]]
    defaults: dict[str, dict[str, str]] = Field(default_factory=dict)

    def completed(self, search: str, sent: dict[str, str]) -> dict[str, str]:
        if search not in self.parameters:
            message = f"the catalog has no transcript search {search}"
            raise ValueError(message)
        names = self.parameters[search]
        unknown = [name for name in sent if name not in names]
        if unknown:
            message = f"{search} takes no parameter {unknown}"
            raise ValueError(message)
        known = self.defaults.get(search, {})
        missing = [n for n in names if n not in sent and n not in known]
        if missing:
            message = f"{search} has no value and no default for {missing}"
            raise ValueError(message)
        return {**sent, **{n: known[n] for n in names if n not in sent}}


class _CatalogParameter(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    initialDisplayValue: str | None = None


class _CatalogSearch(BaseModel):
    model_config = ConfigDict(extra="ignore")

    urlSegment: str
    paramNames: list[str] = Field(default_factory=list)
    parameters: list[_CatalogParameter] | None = None


class _CatalogFile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    searches: dict[str, list[_CatalogSearch]]


def read_catalog(path: Path) -> SearchCatalog:
    held = _CatalogFile.model_validate_json(gzip.decompress(path.read_bytes()))
    searches = held.searches.get(TRANSCRIPT, [])
    return SearchCatalog(
        parameters={s.urlSegment: s.paramNames for s in searches},
        defaults={
            s.urlSegment: {
                p.name: p.initialDisplayValue
                for p in s.parameters or []
                if p.initialDisplayValue is not None
            }
            for s in searches
        },
    )
