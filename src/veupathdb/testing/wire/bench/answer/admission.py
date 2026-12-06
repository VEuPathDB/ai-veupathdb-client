from __future__ import annotations

from veupathdb.testing.wire.bench.answer.model import AnswerRequest, FamilyName, Miss
from veupathdb.testing.wire.key import FAKE_USER_ID

_USER = "{u}"
_NUMBERED = ("{id}",)


def admitted(request: AnswerRequest, family: FamilyName) -> Miss | None:
    slots = request.slots()
    if _USER in slots and slots[_USER] != str(FAKE_USER_ID):
        return Miss(reason=f"user {slots[_USER]} is not the bench user")
    for name in _NUMBERED:
        if name in slots and not slots[name].isdigit():
            return Miss(reason=f"id {slots[name]} is not a number")
    if family != "keyed" and request.query:
        return Miss(reason=f"a query on a {family} request")
    return None
