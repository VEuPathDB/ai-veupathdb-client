from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from veupathdb.testing.wire.bench.answer import computed, keyed, state
from veupathdb.testing.wire.bench.answer.model import AnswerRequest, Family, FamilyName
from veupathdb.testing.wire.bench.inventory import class_of

FAMILIES: Mapping[FamilyName, Family] = MappingProxyType(
    {"keyed": keyed.answer, "state": state.answer, "computed": computed.answer}
)


def family_of(request: AnswerRequest) -> FamilyName | None:
    match class_of(request.method, request.path):
        case "keyed" | "state" | "computed" as name:
            return name
        case "miss":
            return None
