import asyncio
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import httpx
import jwt
import pytest

from veupathdb.testing.wire import (
    FAKE_USER_ID,
    Cassette,
    CassetteHeader,
    Exchange,
    Played,
    WireStore,
)
from veupathdb.testing.wire.models import Method
from veupathdb.testing.wire.refresh import UnsafeRequestError, WdkSession, refresh

HOST = "qa.plasmodb.org"
SERVICE = "/plasmo.qa/service"
REAL_ID = 31337
EMAIL = "acct@example.org"
CASSETTE = "feature@plasmodb/a.spec.ts/one-1"
FAKE_STEPS = f"{SERVICE}/users/{FAKE_USER_ID}/steps"
REGISTERED = jwt.encode(
    {"sub": "1", "is_guest": False, "exp": 4102444800}, "k" * 32, algorithm="HS256"
)


class Upstream:
    def __init__(self) -> None:
        self.next_id = 5000
        self.deleted: list[str] = []
        self.sent: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.sent.append(f"{request.method} {path}")
        fixed = {
            f"{SERVICE}/login": httpx.Response(
                204, headers={"set-cookie": f"Authorization={REGISTERED}; Path=/"}
            ),
            f"{SERVICE}/users/current": httpx.Response(
                200, json={"id": REAL_ID, "email": EMAIL, "isGuest": False}
            ),
            SERVICE: httpx.Response(200, json={"buildNumber": 70}),
        }
        return fixed.get(path) or self._steps(request, path)

    def _steps(self, request: httpx.Request, path: str) -> httpx.Response:
        steps = f"{SERVICE}/users/{REAL_ID}/steps"
        if request.method == "POST" and path == steps:
            self.next_id += 1
            return httpx.Response(200, json={"id": self.next_id, "owner": EMAIL})
        found = re.fullmatch(rf"{steps}/(\d+)", path)
        if found and request.method == "GET":
            return httpx.Response(200, json={"id": int(found[1]), "estimatedSize": 12})
        if found and request.method == "DELETE":
            self.deleted.append(found[1])
            return httpx.Response(204)
        return httpx.Response(404, json={"path": path})


def _exchange(
    seq: int, method: Method, path: str, epoch: int, store: WireStore, body: bytes
) -> Exchange:
    return Exchange(
        seq=seq,
        host=HOST,
        method=method,
        path=path,
        body='{"searchName": "GenesByTaxon"}' if method == "POST" else None,
        credential="registered",
        epoch=epoch,
        status=200 if body else 204,
        content_type="application/json",
        response=store.put_body(body) if body else None,
    )


def _write(store: WireStore, cassette: str, *exchanges: Exchange) -> None:
    store.write_cassette(
        Cassette(
            header=CassetteHeader(
                cassette=cassette,
                recorded_at=datetime(2026, 11, 1, tzinfo=UTC),
                builds={HOST: 69},
            ),
            exchanges=list(exchanges),
        )
    )


def _session(upstream: Upstream) -> WdkSession:
    return WdkSession(
        {HOST: f"https://{HOST}{SERVICE}"},
        httpx.AsyncClient(transport=httpx.MockTransport(upstream)),
    )


async def test_a_refreshed_cassette_replays_with_the_new_ids(tmp_path: Path) -> None:
    store = WireStore(tmp_path)
    _write(
        store,
        CASSETTE,
        _exchange(0, "POST", FAKE_STEPS, 0, store, b'{"id": 100}'),
        _exchange(
            1, "GET", f"{FAKE_STEPS}/100", 1, store, b'{"id": 100, "estimatedSize": 10}'
        ),
        _exchange(2, "DELETE", f"{FAKE_STEPS}/100", 1, store, b""),
    )
    upstream = Upstream()

    result = await refresh(tmp_path, _session(upstream), EMAIL, "pw", HOST)

    assert result.errors == []
    assert [row.counts for row in result.rows] == [
        [f"GET {FAKE_STEPS}/100 estimatedSize 10 -> 12"]
    ]
    assert upstream.deleted == ["5001"]
    refreshed = WireStore(tmp_path).read_cassette(CASSETTE)
    assert refreshed is not None
    assert [e.path for e in refreshed.exchanges] == [
        FAKE_STEPS,
        f"{FAKE_STEPS}/5001",
        f"{FAKE_STEPS}/5001",
    ]
    assert refreshed.header.builds == {HOST: 70}
    played = Played(refreshed, {})
    created = played.take(refreshed.exchanges[0].key(), write=True)
    assert created is not None
    assert created.response is not None
    new_id = json.loads(WireStore(tmp_path).read_body(created.response))["id"]
    assert new_id == 5001
    read = played.take(
        Exchange.model_validate(
            {**refreshed.exchanges[1].model_dump(), "path": f"{FAKE_STEPS}/{new_id}"}
        ).key(),
        write=False,
    )
    assert read is not None
    assert played.take(refreshed.exchanges[2].key(), write=True) is not None
    assert played.unsent_writes() == []
    body = json.loads(WireStore(tmp_path).read_body(created.response))
    assert body["owner"] == "e2e-account@strategist.test"


async def test_an_unmapped_id_keeps_the_old_cassette_and_sweeps(tmp_path: Path) -> None:
    store = WireStore(tmp_path)
    _write(
        store,
        CASSETTE,
        _exchange(0, "POST", FAKE_STEPS, 0, store, b'{"id": 100}'),
        _exchange(1, "GET", f"{FAKE_STEPS}/314", 1, store, b'{"id": 314}'),
    )
    before = (tmp_path / f"cassettes/{CASSETTE}.jsonl").read_text()
    upstream = Upstream()

    result = await refresh(tmp_path, _session(upstream), EMAIL, "pw", HOST)

    assert len(result.errors) == 1
    assert CASSETTE in result.errors[0]
    assert "314" in result.errors[0]
    assert (tmp_path / f"cassettes/{CASSETTE}.jsonl").read_text() == before
    assert upstream.deleted == ["5001"]
    assert f"GET {SERVICE}/users/{REAL_ID}/steps/314" not in upstream.sent


async def test_a_refused_sign_in_stops_the_refresh(tmp_path: Path) -> None:
    def refused(request: httpx.Request) -> httpx.Response:
        del request
        return httpx.Response(401)

    session = WdkSession(
        {HOST: f"https://{HOST}{SERVICE}"},
        httpx.AsyncClient(transport=httpx.MockTransport(refused)),
    )
    with pytest.raises(PermissionError, match="refused"):
        await refresh(tmp_path, session, EMAIL, "pw", HOST)


@pytest.mark.parametrize(
    ("host", "path"),
    [
        ("evil.example.org", FAKE_STEPS),
        (HOST, "steps"),
        (HOST, "//evil.example.org/x"),
        (HOST, "/x@evil.example.org/y"),
        (HOST, "/https://evil.example.org/y"),
        (HOST, f"{SERVICE}/../../x"),
        (HOST, f"{SERVICE}/x?token=1"),
        (HOST, f"{SERVICE}/x#frag"),
        (HOST, f"{SERVICE}/x%2F%2Fevil.example.org"),
    ],
)
async def test_a_cassette_off_the_configured_services_is_refused_unsent(
    tmp_path: Path, host: str, path: str
) -> None:
    store = WireStore(tmp_path)
    crafted = _exchange(0, "GET", FAKE_STEPS, 0, store, b'{"id": 1}').model_copy(
        update={"host": host, "path": path}
    )
    _write(store, CASSETTE, crafted)
    upstream = Upstream()

    result = await refresh(tmp_path, _session(upstream), EMAIL, "pw", HOST)

    assert len(result.errors) == 1
    assert CASSETTE in result.errors[0]
    assert [
        sent for sent in upstream.sent if "evil" in sent or sent.endswith("/x")
    ] == []
    assert upstream.sent == [
        f"POST {SERVICE}/login",
        f"GET {SERVICE}/users/current",
        f"GET {SERVICE}",
    ]


async def test_a_sweep_off_the_configured_services_is_refused() -> None:
    upstream = Upstream()
    session = _session(upstream)
    with pytest.raises(UnsafeRequestError, match=r"evil\.example\.org"):
        await session.sweep("evil.example.org", f"{SERVICE}/users/{REAL_ID}/steps/1")
    with pytest.raises(UnsafeRequestError, match="plain service path"):
        await session.sweep(HOST, "//evil.example.org/steps/1")
    assert upstream.sent == []


def test_a_url_is_built_from_the_configured_service() -> None:
    url = _session(Upstream()).url(HOST, f"{SERVICE}/users/1/steps")
    assert str(url) == f"https://{HOST}{SERVICE}/users/1/steps"
    assert url.query == b""


class _FailingDelete(Upstream):
    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "DELETE" and not self.deleted and not self.refused:
            self.refused = True
            self.sent.append(f"{request.method} {request.url.path}")
            return httpx.Response(500)
        return super().__call__(request)

    refused = False


async def test_a_delete_that_fails_is_swept_again(tmp_path: Path) -> None:
    store = WireStore(tmp_path)
    _write(
        store,
        CASSETTE,
        _exchange(0, "POST", FAKE_STEPS, 0, store, b'{"id": 100}'),
        _exchange(1, "DELETE", f"{FAKE_STEPS}/100", 1, store, b""),
    )
    upstream = _FailingDelete()

    await refresh(tmp_path, _session(upstream), EMAIL, "pw", HOST)

    assert upstream.deleted == ["5001"]
    assert upstream.sent.count(f"DELETE {SERVICE}/users/{REAL_ID}/steps/5001") == 2


class _Cancelled(Upstream):
    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and "/steps/" in request.url.path:
            raise asyncio.CancelledError
        return super().__call__(request)


async def test_a_cancelled_cassette_still_sweeps(tmp_path: Path) -> None:
    store = WireStore(tmp_path)
    _write(
        store,
        CASSETTE,
        _exchange(0, "POST", FAKE_STEPS, 0, store, b'{"id": 100}'),
        _exchange(1, "GET", f"{FAKE_STEPS}/100", 1, store, b'{"id": 100}'),
    )
    upstream = _Cancelled()

    with pytest.raises(asyncio.CancelledError):
        await refresh(tmp_path, _session(upstream), EMAIL, "pw", HOST)

    assert upstream.deleted == ["5001"]


async def test_a_failed_cassette_names_the_steps_it_swept(tmp_path: Path) -> None:
    store = WireStore(tmp_path)
    _write(
        store,
        CASSETTE,
        _exchange(0, "POST", FAKE_STEPS, 0, store, b'{"id": 100}'),
        _exchange(1, "GET", f"{FAKE_STEPS}/314", 1, store, b'{"id": 314}'),
    )

    result = await refresh(tmp_path, _session(Upstream()), EMAIL, "pw", HOST)

    assert f"swept {SERVICE}/users/{REAL_ID}/steps/5001" in result.errors[0]
