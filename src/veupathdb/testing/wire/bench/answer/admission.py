from __future__ import annotations

from veupathdb.testing.wire.bench.answer.model import AnswerRequest, FamilyName, Miss
from veupathdb.testing.wire.key import FAKE_USER_ID

_USER = "{u}"
_ID = "{id}"
_WDK_ACCOUNT = "/users/{u}/"


def _number(slot: str) -> int | None:
    return int(slot) if slot.isdecimal() else None


def admitted(request: AnswerRequest, family: FamilyName) -> Miss | None:
    slots = request.slots()
    if _USER in slots and _number(slots[_USER]) != FAKE_USER_ID:
        return Miss(reason=f"user {slots[_USER]} is not the bench user")
    numbered = request.shape().template.startswith(_WDK_ACCOUNT)
    if numbered and _ID in slots and _number(slots[_ID]) is None:
        return Miss(reason=f"id {slots[_ID]} is not a number")
    if family != "keyed" and request.query:
        return Miss(reason=f"a query on a {family} request")
    return None
