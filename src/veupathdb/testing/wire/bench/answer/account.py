from __future__ import annotations

import re
from weakref import WeakKeyDictionary

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from veupathdb.json_types import JSONObject
from veupathdb.testing.wire.bench.answer.recorded import compact
from veupathdb.testing.wire.bench.inventory import shape_of
from veupathdb.testing.wire.bench.snapshot import Snapshot

PERMISSIONS = "/eda/permissions"
STUDIES = "/eda/studies"
_BASKETS = ("ByRealtimeBasket", "BySnapshotBasket")
_USER_DATASETS = "UserDataset"
_USER_SUBMITTED = "user_submitted"
DEFINITIONS = frozenset(
    {
        "/record-types/{rt}/searches/{s}",
        "/record-types/{rt}/searches/{s}/refreshed-dependent-params",
    }
)
_OK = 200
_STUDY = "/eda/studies/{id}"
_STUDY_ID = re.compile(r"STUDY_[0-9A-Za-z]+")
_OBJECT: TypeAdapter[JSONObject] = TypeAdapter(JSONObject)
_OBJECTS: TypeAdapter[list[JSONObject]] = TypeAdapter(list[JSONObject])


class _Permission(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    is_user_study: bool = Field(alias="isUserStudy")


class _Study(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    source_type: str = Field(alias="sourceType")


class _Granted(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    study_id: str = Field(alias="studyId")
    is_user_study: bool = Field(alias="isUserStudy")


class _Permissions(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    per_dataset: dict[str, _Granted] = Field(alias="perDataset")


class _StudyRead(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)

    study: _Permission


_USER_STUDIES: WeakKeyDictionary[Snapshot, frozenset[str]] = WeakKeyDictionary()


def _user_studies(snapshot: Snapshot) -> frozenset[str]:
    held = _USER_STUDIES.get(snapshot)
    if held is not None:
        return held
    found: set[str] = set()
    for exchange in snapshot.state:
        body = snapshot.state.body(exchange)
        if exchange.path == PERMISSIONS and exchange.status == _OK and body:
            granted = _Permissions.model_validate_json(body).per_dataset.values()
            found |= {g.study_id for g in granted if g.is_user_study}
    for exchange in snapshot.keyed:
        shape = shape_of(exchange.method, exchange.path)
        if (shape.method, shape.template, exchange.status) == ("GET", _STUDY, _OK):
            read = _StudyRead.model_validate_json(snapshot.keyed.body(exchange))
            if read.study.is_user_study:
                found.add(exchange.path.rsplit("/", 1)[-1])
    _USER_STUDIES[snapshot] = frozenset(found)
    return _USER_STUDIES[snapshot]


def account_study(path: str, body: bytes, snapshot: Snapshot) -> str | None:
    named = set(_STUDY_ID.findall(path)) | set(
        _STUDY_ID.findall(body.decode(errors="replace"))
    )
    owned = sorted(named & _user_studies(snapshot))
    if owned:
        return f"study {owned[0]} belongs to the recorded account"
    return None


def account_search(search: str) -> str | None:
    if search.endswith(_BASKETS) or _USER_DATASETS in search:
        return f"search {search} reads the account's basket or datasets"
    return None


def without_user_studies(template: str, body: bytes) -> bytes:
    whole = _OBJECT.validate_json(body)
    if template == PERMISSIONS:
        held = _OBJECT.validate_python(whole["perDataset"])
        whole["perDataset"] = {
            name: entry
            for name, entry in held.items()
            if not _Permission.model_validate(entry).is_user_study
        }
    if template == STUDIES:
        whole["studies"] = [
            study
            for study in _OBJECTS.validate_python(whole["studies"])
            if _Study.model_validate(study).source_type != _USER_SUBMITTED
        ]
    return compact(whole)
