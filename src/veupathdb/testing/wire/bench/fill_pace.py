from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from email.utils import parsedate_to_datetime

import httpx

from veupathdb.settings import library_agent
from veupathdb.testing.wire.bench.clock import Clock

FILL_AGENT = "strategist-benchmark-fill (+https://github.com/VEuPathDB/pathfinder-app)"
_THROTTLED = frozenset({429, 503})
_FIRST_BACKOFF = 30.0
_LONGEST_BACKOFF = 600.0
_SLOWED_FOR = 100
_ACROSS_SITES = 3
_MOST_THROTTLES = 5


def fill_headers() -> dict[str, str]:
    return {"User-Agent": f"{library_agent()} {FILL_AGENT}"}


def retry_after(value: str | None, now: datetime) -> float | None:
    if value is None:
        return None
    if value.strip().isdigit():
        return float(value)
    try:
        until = parsedate_to_datetime(value)
    except TypeError, ValueError:
        return None
    if until.tzinfo is None:
        return None
    return max(0.0, (until - now).total_seconds())


@dataclass
class Site:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last: datetime | None = None
    slowed: int = 0
    throttles: int = 0
    halted: str | None = None


class Pace:
    def __init__(self, clock: Clock, gap_seconds: float) -> None:
        self.clock = clock
        self.gap_seconds = gap_seconds
        self.across = asyncio.Semaphore(_ACROSS_SITES)
        self._sites: dict[str, Site] = {}

    def site(self, host: str) -> Site:
        return self._sites.setdefault(host, Site())

    async def keep_gap(self, site: Site) -> None:
        gap = self.gap_seconds * (2 if site.slowed else 1)
        site.slowed = max(0, site.slowed - 1)
        if site.last is not None:
            waited = (self.clock.now() - site.last).total_seconds()
            if waited < gap:
                await self.clock.sleep(gap - waited)
        site.last = self.clock.now()

    def backoff(self, site: Site, response: httpx.Response) -> float | None:
        if response.status_code not in _THROTTLED:
            site.throttles = 0
            return None
        named = retry_after(response.headers.get("Retry-After"), self.clock.now())
        exponential = _FIRST_BACKOFF * 2**site.throttles
        site.throttles += 1
        site.slowed = _SLOWED_FOR
        return named if named is not None else min(exponential, _LONGEST_BACKOFF)

    def halt(self, site: Site, host: str, wait: float) -> str | None:
        if site.throttles >= _MOST_THROTTLES:
            site.halted = f"{site.throttles} throttles in a row from {host}"
        elif wait > _LONGEST_BACKOFF:
            site.halted = f"{host} asks for a pause of {wait:g} s"
        return site.halted
