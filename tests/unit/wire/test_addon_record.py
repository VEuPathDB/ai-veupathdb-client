import json
import re
from pathlib import Path

import pytest
from mitmproxy import http
from mitmproxy.flow import Error
from tests.unit.wire._flows import PLASMO, SERVICE, answer, answered_json, control, flow

from veupathdb.testing.wire import ACCOUNT_EMAIL, FAKE_USER_ID, STACK, WireStore, redact
from veupathdb.testing.wire.addon import WireAddon
from veupathdb.testing.wire.signing import SigningKey

CASSETTE = "feature@plasmodb/a.spec.ts/one-1"
REAL_ID = 376543210
EMAIL = "researcher@example.org"
QA_KEY = SigningKey.generate()
TOKEN = QA_KEY.sign({"sub": str(REAL_ID), "is_guest": False, "exp": 4102444800})
AUTH = {"cookie": f"Authorization={TOKEN}; JSESSIONID=SESSIONVALUE1234"}


def _round_trip(
    addon: WireAddon,
    method: str,
    path: str,
    status: int,
    body: object,
    sent: bytes = b"",
) -> http.HTTPFlow:
    made = flow(method, f"https://{PLASMO}{path}", sent, AUTH)
    addon.request(made)
    assert made.response is None
    made.response = http.Response.make(
        status,
        json.dumps(body).encode(),
        {
            "content-type": "application/json",
            "set-cookie": "JSESSIONID=SESSIONVALUE1234; Path=/",
        },
    )
    addon.response(made)
    return made


class _Signer:
    def __init__(self) -> None:
        self.signed: list[str] = []

    def __call__(self) -> str:
        token = QA_KEY.sign(
            {
                "sub": str(REAL_ID),
                "is_guest": False,
                "exp": 4102444800 + len(self.signed),
            }
        )
        self.signed.append(token)
        return token


def _recorder(tmp_path: Path, signer: _Signer | None = None) -> WireAddon:
    addon = WireAddon(
        "record", WireStore(tmp_path), frozenset({PLASMO}), signer=signer or _Signer()
    )
    _round_trip(
        addon,
        "GET",
        f"{SERVICE}/users/current",
        200,
        {
            "id": REAL_ID,
            "email": EMAIL,
            "isGuest": False,
            "properties": {"firstName": "Ada"},
        },
    )
    _round_trip(addon, "GET", SERVICE, 200, {"buildNumber": 69})
    return addon


def test_a_passing_test_is_written_redacted(tmp_path: Path) -> None:
    addon = _recorder(tmp_path)
    addon.request(control("POST", "begin", {"cassette": CASSETTE}))
    _round_trip(
        addon,
        "POST",
        f"{SERVICE}/users/{REAL_ID}/steps",
        200,
        {"id": 7, "owner": EMAIL, "displayName": "Ada"},
        json.dumps({"searchName": "GenesByTaxon"}).encode(),
    )
    _round_trip(addon, "GET", f"{SERVICE}/users/{REAL_ID}/steps/7", 200, {"id": 7})
    end = control("POST", "end", {"cassette": CASSETTE, "keep": True})
    addon.request(end)
    finish = control("POST", "finish")
    addon.request(finish)

    assert answered_json(end) == {"written": True}
    store = WireStore(tmp_path)
    cassette = store.read_cassette(CASSETTE)
    assert cassette is not None
    assert [(e.method, e.path, e.epoch, e.set_cookies) for e in cassette.exchanges] == [
        ("POST", f"{SERVICE}/users/{FAKE_USER_ID}/steps", 0, ["JSESSIONID"]),
        ("GET", f"{SERVICE}/users/{FAKE_USER_ID}/steps/7", 1, ["JSESSIONID"]),
    ]
    assert cassette.header.builds == {PLASMO: 69}
    response = cassette.exchanges[0].response
    assert response is not None
    assert json.loads(store.read_body(response)) == {
        "id": 7,
        "owner": ACCOUNT_EMAIL,
        "displayName": "E2E",
    }
    everything = b"".join(path.read_bytes() for path in tmp_path.rglob("*.jsonl"))
    for secret in (str(REAL_ID).encode(), EMAIL.encode(), b"SESSIONVALUE1234", b"eyJ"):
        assert secret not in everything
    stack = store.read_cassette(STACK)
    assert stack is not None
    assert [e.path for e in stack.exchanges] == [SERVICE]
    assert store.read_manifest().cassettes == 1


def test_a_failed_test_is_not_written(tmp_path: Path) -> None:
    addon = _recorder(tmp_path)
    addon.request(control("POST", "begin", {"cassette": CASSETTE}))
    _round_trip(addon, "GET", f"{SERVICE}/users/{REAL_ID}/steps/7", 200, {"id": 7})
    end = control("POST", "end", {"cassette": CASSETTE, "keep": False})
    addon.request(end)

    assert answered_json(end) == {"written": False}
    assert WireStore(tmp_path).read_cassette(CASSETTE) is None


def test_a_failed_test_keeps_the_reads_every_test_is_answered(tmp_path: Path) -> None:
    addon = _recorder(tmp_path)
    addon.request(control("POST", "begin", {"cassette": CASSETTE}))
    _round_trip(addon, "GET", "/eda/studies", 200, {"studies": [], "owner": EMAIL})
    _round_trip(addon, "GET", "/eda/permissions", 200, {"perDataset": {}})
    _round_trip(addon, "GET", f"{SERVICE}/record-types/gene", 500, {"error": "down"})
    addon.request(control("POST", "end", {"cassette": CASSETTE, "keep": False}))
    addon.request(control("POST", "finish"))

    store = WireStore(tmp_path)
    stack = store.read_cassette(STACK)
    assert stack is not None
    assert [e.path for e in stack.exchanges] == [SERVICE, "/eda/studies"]
    response = stack.exchanges[1].response
    assert response is not None
    assert json.loads(store.read_body(response)) == {
        "studies": [],
        "owner": ACCOUNT_EMAIL,
    }
    assert store.read_cassette(CASSETTE) is None


def test_a_recorder_that_never_saw_the_account_writes_nothing(tmp_path: Path) -> None:
    addon = WireAddon(
        "record", WireStore(tmp_path), frozenset({PLASMO}), signer=_Signer()
    )
    addon.request(control("POST", "begin", {"cassette": CASSETTE}))
    _round_trip(addon, "GET", f"{SERVICE}/users/{REAL_ID}/steps/7", 200, {"id": 7})
    end = control("POST", "end", {"cassette": CASSETTE})
    addon.request(end)

    assert answer(end).status_code == 500
    assert list(tmp_path.rglob("*.jsonl")) == []


def test_a_leak_the_redactor_misses_is_refused(tmp_path: Path) -> None:
    addon = _recorder(tmp_path)
    addon.request(control("POST", "begin", {"cassette": CASSETTE}))
    _round_trip(
        addon, "GET", f"{SERVICE}/x", 200, {"note": "res&#101;archer@example.org"}
    )
    end = control("POST", "end", {"cassette": CASSETTE})
    addon.request(end)

    assert answer(end).status_code == 500
    outcome = answered_json(end)
    assert isinstance(outcome, dict)
    assert "email" in outcome["error"]
    assert WireStore(tmp_path).read_cassette(CASSETTE) is None


def test_the_login_and_the_current_user_are_never_recorded(tmp_path: Path) -> None:
    addon = _recorder(tmp_path)
    _round_trip(addon, "POST", f"{SERVICE}/login", 302, {})
    addon.request(control("POST", "finish"))
    stack = WireStore(tmp_path).read_cassette(STACK)
    assert stack is not None
    assert [e.path for e in stack.exchanges] == [SERVICE]


def test_an_auth_key_header_is_a_secret(tmp_path: Path) -> None:
    addon = _recorder(tmp_path)
    addon.request(control("POST", "begin", {"cassette": CASSETTE}))
    made = flow(
        "GET",
        f"https://{PLASMO}/eda/apps",
        b"",
        {**AUTH, "Auth-Key": "OPAQUEEDAKEY42"},
    )
    addon.request(made)
    made.response = http.Response.make(200, b'{"echo": "opaqueedakey42"}', {})
    addon.response(made)
    end = control("POST", "end", {"cassette": CASSETTE})
    addon.request(end)

    assert answered_json(end) == {"written": True}
    cassette = WireStore(tmp_path).read_cassette(CASSETTE)
    assert cassette is not None
    response = cassette.exchanges[0].response
    assert response is not None
    assert WireStore(tmp_path).read_body(response) == b'{"echo": "wire-redacted"}'


def test_each_test_is_signed_in_anew_and_its_token_is_redacted(tmp_path: Path) -> None:
    signer = _Signer()
    addon = _recorder(tmp_path, signer)
    first = control("POST", "begin", {"cassette": CASSETTE})
    addon.request(first)
    token = signer.signed[0]
    _round_trip(addon, "GET", f"{SERVICE}/x", 200, {"echo": token})
    addon.request(control("POST", "end", {"cassette": CASSETTE}))
    second = control("POST", "begin", {"cassette": f"{CASSETTE}-2"})
    addon.request(second)

    assert answered_json(first) == {"cassette": CASSETTE, "token": token}
    assert answered_json(second) == {
        "cassette": f"{CASSETTE}-2",
        "token": signer.signed[1],
    }
    assert signer.signed[0] != signer.signed[1]
    assert token.encode() not in b"".join(
        p.read_bytes() for p in tmp_path.rglob("*") if p.is_file()
    )


def test_a_recorder_needs_a_signer(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="signs"):
        WireAddon("record", WireStore(tmp_path), frozenset({PLASMO}))


def test_the_proxys_own_answers_are_never_recorded(tmp_path: Path) -> None:
    addon = _recorder(tmp_path)
    for made in (
        control("GET", "health"),
        control("POST", "begin", {"cassette": CASSETTE}),
    ):
        addon.request(made)
        addon.response(made)
    elsewhere = flow("GET", "https://example.org/x", b"", AUTH)
    addon.request(elsewhere)
    addon.response(elsewhere)
    end = control("POST", "end", {"cassette": CASSETTE})
    addon.request(end)
    addon.response(end)
    addon.request(control("POST", "finish"))

    stack = WireStore(tmp_path).read_cassette(STACK)
    assert stack is not None
    assert {exchange.host for exchange in stack.exchanges} == {PLASMO}


def _one_test(
    addon: WireAddon, cassette: str, session: str, echo: str
) -> http.HTTPFlow:
    addon.request(control("POST", "begin", {"cassette": cassette}))
    made = flow(
        "GET",
        f"https://{PLASMO}{SERVICE}/x",
        b"",
        {"cookie": f"Authorization={TOKEN}; JSESSIONID={session}"},
    )
    addon.request(made)
    made.response = http.Response.make(200, json.dumps({"echo": echo}).encode(), {})
    addon.response(made)
    end = control("POST", "end", {"cassette": cassette})
    addon.request(end)
    return end


def test_a_secret_of_an_earlier_test_is_refused_in_a_later_one(tmp_path: Path) -> None:
    addon = _recorder(tmp_path)
    first = _one_test(addon, CASSETTE, "FIRSTSESSION1234", "nothing")
    later = _one_test(addon, f"{CASSETTE}-2", "LATERSESSION5678", "firstsession1234")

    assert answered_json(first) == {"written": True}
    assert answer(later).status_code == 500
    outcome = answered_json(later)
    assert isinstance(outcome, dict)
    assert "secret" in outcome["error"]
    assert WireStore(tmp_path).read_cassette(f"{CASSETTE}-2") is None


def test_a_test_is_redacted_with_the_secrets_it_carried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    addon = _recorder(tmp_path)
    for n in range(30):
        _one_test(addon, f"{CASSETTE}-{n}", f"EARLIERSESSION{n:04d}", "nothing")
    compiled: list[str] = []
    real = redact._secret

    def counted(secret: str) -> re.Pattern[bytes]:
        compiled.append(secret)
        return real(secret)

    monkeypatch.setattr(redact, "_secret", counted)
    end = _one_test(addon, f"{CASSETTE}-last", "LASTSESSION00001", "lastsession00001")

    assert answered_json(end) == {"written": True}
    assert "LASTSESSION00001" in compiled
    assert not any(secret.startswith("EARLIERSESSION") for secret in compiled)
    cassette = WireStore(tmp_path).read_cassette(f"{CASSETTE}-last")
    assert cassette is not None
    response = cassette.exchanges[0].response
    assert response is not None
    assert WireStore(tmp_path).read_body(response) == b'{"echo": "wire-redacted"}'


def test_a_test_with_a_request_the_site_never_answered_is_not_written(
    tmp_path: Path,
) -> None:
    addon = _recorder(tmp_path)
    addon.request(control("POST", "begin", {"cassette": CASSETTE}))
    _round_trip(addon, "GET", f"{SERVICE}/users/{REAL_ID}/steps/7", 200, {"id": 7})
    lost = flow(
        "POST",
        f"https://{PLASMO}{SERVICE}/users/{REAL_ID}/steps",
        b'{"searchName": "GenesByTaxon"}',
        AUTH,
    )
    addon.request(lost)
    lost.error = Error("Connection reset by peer")
    addon.error(lost)
    end = control("POST", "end", {"cassette": CASSETTE, "keep": True})
    addon.request(end)

    assert answered_json(end) == {
        "written": False,
        "report": (
            f"WDK record: 1 request had no answer from the site ({CASSETTE}).\n"
            f"  POST {PLASMO} {SERVICE}/users/{FAKE_USER_ID}/steps\n"
            "    Connection reset by peer"
        ),
    }
    assert WireStore(tmp_path).read_cassette(CASSETTE) is None


def test_a_request_no_test_sent_that_the_site_never_answered_is_ignored(
    tmp_path: Path,
) -> None:
    addon = _recorder(tmp_path)
    lost = flow("GET", f"https://{PLASMO}{SERVICE}/record-types", b"")
    addon.request(lost)
    lost.error = Error("Connection reset by peer")
    addon.error(lost)
    addon.request(control("POST", "begin", {"cassette": CASSETTE}))
    _round_trip(addon, "GET", f"{SERVICE}/users/{REAL_ID}/steps/7", 200, {"id": 7})
    end = control("POST", "end", {"cassette": CASSETTE, "keep": True})
    addon.request(end)

    assert answered_json(end) == {"written": True}
