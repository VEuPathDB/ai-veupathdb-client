from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_scoped: ContextVar[float | None] = ContextVar("veupathdb_send_budget", default=None)


def budget_of_the_send(seconds: float | None) -> float | None:
    scoped = _scoped.get()
    if seconds is None or scoped is None:
        return scoped if seconds is None else seconds
    return min(seconds, scoped)


@contextmanager
def send_budget(seconds: float) -> Iterator[None]:
    reset = _scoped.set(budget_of_the_send(seconds))
    try:
        yield
    finally:
        _scoped.reset(reset)


__all__ = ["budget_of_the_send", "send_budget"]
