from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from types import MappingProxyType
from typing import Literal

from pydantic import BaseModel

from veupathdb.testing.wire.store import WireStore

ShapeClass = Literal["keyed", "computed", "state", "miss"]

_SERVICE = re.compile(r"^/[^/]+/service(?=/|$)")
_SITE_PAGE = re.compile(r"^/[^/]+/app(?:/.*)?$")
_COLUMN_REPORT = re.compile(r"(/reports/)[^/]+(-histogram|-wordCloud)$")
_PARAM_REPORT = re.compile(
    r"(/searches/\{s\}/)[^/]+(/ontology-term-summary|/summary-counts)$"
)
_NAMED = frozenset({"current"})

_WDK: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "users": ("{u}",),
        "steps": ("{id}",),
        "strategies": ("{id}",),
        "record-types": ("{rt}",),
        "searches": ("{s}",),
        "columns": ("{c}",),
        "analyses": ("{a}",),
        "analysis-types": ("{t}",),
        "datasets": ("{id}",),
        "temporary-results": ("{id}",),
    }
)
_EDA: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "users": ("{u}",),
        "studies": ("{id}",),
        "entities": ("{e}",),
        "variables": ("{v}",),
        "jobs": ("{id}",),
        "analyses": ("{p}", "{id}"),
    }
)
_VDI: Mapping[str, tuple[str, ...]] = MappingProxyType({"datasets": ("{id}",)})


class Shape(BaseModel, frozen=True):
    method: str
    template: str

    @property
    def kind(self) -> str:
        return f"{self.method} {self.template}"


def _placed(segments: list[str], rules: Mapping[str, tuple[str, ...]]) -> list[str]:
    placed: list[str] = []
    pending: list[str] = []
    for segment in segments:
        if pending and segment not in _NAMED:
            placed.append(pending.pop(0))
            continue
        pending = list(rules[segment]) if segment in rules else []
        placed.append(segment)
    return placed


def _template(path: str) -> str:
    segments = path.strip("/").split("/")
    match segments[0]:
        case "eda":
            rules = _EDA
        case "vdi":
            rules = _VDI
        case _:
            rules = _WDK
    placed = "/" + "/".join(_placed(segments, rules))
    return _PARAM_REPORT.sub(r"\1{param}\2", _COLUMN_REPORT.sub(r"\1{c}\2", placed))


def shape_of(method: str, path: str) -> Shape:
    if _SITE_PAGE.fullmatch(path):
        return Shape(method=method, template="/{p}/app")
    stripped = _SERVICE.sub("", path, count=1) or "/"
    return Shape(method=method, template=_template(stripped))


def slots_of(path: str, shape: Shape) -> dict[str, str]:
    names = shape.template.strip("/").split("/")
    values = path.strip("/").split("/")[-len(names) :]
    return {
        name: value
        for name, value in zip(names, values, strict=True)
        if name.startswith("{")
    }


def tally(store: WireStore) -> dict[Shape, int]:
    return dict(
        Counter(
            shape_of(exchange.method, exchange.path)
            for cassette in store.cassettes()
            for exchange in cassette.exchanges
        )
    )


CLASSES: Mapping[str, ShapeClass] = MappingProxyType(
    {
        "POST /record-types/{rt}/searches/{s}/reports/standard": "computed",
        "POST /record-types/{rt}/searches/{s}/reports/aiExpression": "keyed",
        "POST /users/{u}/steps/{id}/reports/standard": "computed",
        "POST /record-types/{rt}/searches/{s}/reports/attributesTabular": "computed",
        "POST /users/{u}/steps/{id}/reports/attributesTabular": "computed",
        "GET /users/{u}/strategies/{id}": "state",
        "POST /users/{u}/steps": "state",
        "GET /record-types/{rt}/searches/{s}": "keyed",
        "POST /record-types/{rt}/searches/{s}": "keyed",
        "GET /users/{u}/steps/{id}": "state",
        "POST /record-types/{rt}/records": "computed",
        "DELETE /users/{u}/strategies/{id}": "state",
        "PATCH /users/{u}/strategies/{id}": "state",
        "POST /users/{u}/strategies": "state",
        "POST /users/{u}/steps/{id}/columns/{c}/reports/byValue": "computed",
        "GET /record-types/{rt}/searches": "keyed",
        "POST /site-search": "keyed",
        "POST /users/{u}/datasets": "state",
        "GET /record-types/{rt}": "keyed",
        "GET /users/{u}/strategies": "state",
        "POST /record-types/{rt}/searches/{s}/refreshed-dependent-params": "keyed",
        "PUT /users/{u}/strategies/{id}/step-tree": "state",
        "GET /users/{u}/steps/{id}/analysis-types/{t}": "state",
        "POST /users/{u}/steps/{id}/analyses": "state",
        "POST /users/{u}/steps/{id}/analyses/{a}/result": "state",
        "GET /users/{u}/steps/{id}/analyses/{a}/result/status": "state",
        "GET /users/{u}/steps/{id}/analyses/{a}/result": "state",
        "POST /users/{u}/strategies/{id}/duplicated-step-tree": "state",
        "PUT /users/{u}/steps/{id}/search-config": "state",
        "DELETE /users/{u}/steps/{id}": "state",
        "POST /users/{u}/steps/{id}/reports/{c}-histogram": "computed",
        "GET /": "keyed",
        "GET /{p}/app": "keyed",
        "GET /eda/permissions": "state",
        "GET /eda/studies": "state",
        "GET /eda/studies/{id}": "keyed",
        "POST /eda/studies/{id}/entities/{e}/count": "keyed",
        "POST /eda/computes/differentialexpression": "keyed",
        "POST /eda/computes/differentialexpression/statistics": "keyed",
        "POST /eda/users/{u}/analyses/{p}": "state",
        "GET /eda/users/{u}/analyses/{p}/{id}": "state",
        "PATCH /eda/users/{u}/analyses/{p}/{id}": "state",
        "GET /vdi/datasets": "state",
        "POST /vdi/datasets": "state",
        "GET /vdi/datasets/{id}": "state",
        "POST /temporary-results": "state",
    }
)


def class_of(method: str, path: str) -> ShapeClass:
    shape = shape_of(method, path)
    return CLASSES.get(shape.kind, "miss")
