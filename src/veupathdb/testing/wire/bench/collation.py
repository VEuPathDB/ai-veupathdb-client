from __future__ import annotations

from collections.abc import Sequence


def folded(value: str) -> str:
    return "".join(c for c in value.casefold() if c.isalnum())


def _decided(keys: Sequence[tuple[str, ...]]) -> bool:
    width = max((len(key) for key in keys), default=0)
    for column in range(width):
        originals: dict[tuple[tuple[str, ...], str], set[str]] = {}
        for key in keys:
            held = originals.setdefault((key[:column], folded(key[column])), set())
            held.add(key[column])
            if len(held) > 1:
                return False
    return True


def collated(keys: Sequence[tuple[str, ...]]) -> list[int] | None:
    if not _decided(keys):
        return None
    return sorted(
        range(len(keys)), key=lambda i: tuple(folded(value) for value in keys[i])
    )
