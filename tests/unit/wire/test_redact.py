from datetime import UTC, datetime
from pathlib import Path

import pytest

from veupathdb.testing.wire import (
    ACCOUNT_EMAIL,
    FAKE_USER_ID,
    Cassette,
    CassetteHeader,
    Exchange,
    Identity,
    LeakError,
    Redactor,
    WireStore,
)

IDENTITY = Identity(
    user_id=376543210,
    email="Researcher.One@Example.org",
    first_name="Ada",
    last_name="Lovelace",
    organization="Analytical Engines",
)
JWT = "eyJhbGciOiJFUzUxMiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl"
SESSION = "9F3A7C1E55B0D2E4"
SLASHED = "k3y/v4lue+tail=="
OPAQUE = ["opaque-token-value", "b3BhcXVlLXRva2VuLXZhbHVl"]
REDACTOR = Redactor(IDENTITY, secrets=[JWT, SESSION, SLASHED])
GUARD = Redactor(IDENTITY, secrets=[JWT, SESSION, SLASHED, *OPAQUE])

VARIANTS = [
    b'{"email": "Researcher.One@Example.org"}',
    b'{"email": "researcher.one@example.org"}',
    b'{"email": "RESEARCHER.ONE@EXAMPLE.ORG"}',
    b'{"email": "researcher.one\\u0040example.org"}',
    b"email=researcher.one%40example.org&x=1",
    b"email=Researcher.One%40Example.org",
    b'{"name": "Ada Lovelace"}',
    b'{"name": "ada lovelace"}',
    b'{"display": "Dr. LOVELACE, Ada (Analytical Engines)"}',
    b'{"org": "analytical engines"}',
    b'{"id": 376543210}',
    b'{"token": "' + JWT.encode() + b'"}',
    b'{"header": "Authorization: Bearer opaque-token-value"}',
    b'{"cookie": "JSESSIONID=' + SESSION.encode() + b'; Path=/"}',
    b'{"cookie": "Authorization=opaque-token-value"}',
    b'{"email": "researcher.one&#64;example.org"}',
    b'{"email": "researcher.one&#x40;example.org"}',
    b"Authorization: Basic b3BhcXVlLXRva2VuLXZhbHVl",
    b'authorization: Digest username="opaque-token-value", realm="x"',
    b'{"Authorization": "Token opaque-token-value"}',
    b"Authorization: Negotiate opaque-token-value",
    b"Cookie: theme=dark; JSESSIONID=" + SESSION.encode() + b"; x=opaque-token-value",
    b"Set-Cookie: JSESSIONID=" + SESSION.encode() + b"; Path=/; HttpOnly",
    b'{"v": "k3y%2Fv4lue%2Btail%3D%3D"}',
    b'{"v": "k3y/v4lue+tail=="}',
    b'{"v": "k3y\\/v4lue+tail=="}',
    b"v=k3y%2Fv4lue%2Btail%3D%3D&w=1",
    b'{"auth_key": "opaque-token-value"}',
    b"Auth-Key: opaque-token-value",
    b"auth-key=opaque-token-value&x=1",
    b"set-cookie=JSESSIONID=" + SESSION.encode() + b"; theme=opaque-token-value",
    b'{"Set-Cookie": "JSESSIONID=' + SESSION.encode() + b'; x=opaque-token-value"}',
]


@pytest.mark.parametrize("body", VARIANTS)
def test_redaction_removes_every_account_value(body: bytes) -> None:
    redacted = REDACTOR.body(body)

    assert GUARD.leaks(redacted) == []
    lowered = redacted.lower()
    for secret in (b"researcher", b"lovelace", b"analytical", b"376543210"):
        assert secret not in lowered
    assert b"opaque-token-value" not in redacted
    assert b"b3BhcXVlLXRva2VuLXZhbHVl" not in redacted
    assert SESSION.encode() not in redacted
    assert b"v4lue" not in redacted


def test_the_placeholders_replace_the_account() -> None:
    body = b'{"id": 376543210, "email": "researcher.one@example.org"}'
    assert REDACTOR.body(body) == (
        f'{{"id": {FAKE_USER_ID}, "email": "{ACCOUNT_EMAIL}"}}'.encode()
    )


def test_the_path_names_the_fake_user() -> None:
    path = REDACTOR.path("/plasmo.qa/service/users/376543210/steps/12")
    assert path == f"/plasmo.qa/service/users/{FAKE_USER_ID}/steps/12"


def test_a_longer_number_that_holds_the_id_is_kept() -> None:
    body = b'{"stepId": 13765432101}'
    assert REDACTOR.body(body) == body


def test_a_name_inside_other_words_is_kept() -> None:
    body = b'{"description": "Adaptive genes"}'
    assert REDACTOR.body(body) == body


@pytest.mark.parametrize("body", VARIANTS)
def test_a_leak_names_what_it_found(body: bytes) -> None:
    assert GUARD.leaks(body) != []


def _cassette(body: str) -> Cassette:
    return Cassette(
        header=CassetteHeader(
            cassette="feature@plasmodb/a.spec.ts/one-1",
            recorded_at=datetime(2026, 11, 24, tzinfo=UTC),
        ),
        exchanges=[
            Exchange(
                seq=0,
                host="qa.plasmodb.org",
                method="POST",
                path="/plasmo.qa/service/users/900000001/steps",
                body=body,
                credential="registered",
                epoch=0,
                status=200,
            )
        ],
    )


def test_a_guarded_store_refuses_to_write_a_cassette_that_leaks(tmp_path: Path) -> None:
    store = WireStore(tmp_path, guard=REDACTOR)
    with pytest.raises(LeakError, match="email"):
        store.write_cassette(_cassette('{"to": "RESEARCHER.ONE@example.org"}'))
    assert list(tmp_path.rglob("*.jsonl")) == []


def test_a_guarded_store_refuses_to_write_a_body_that_leaks(tmp_path: Path) -> None:
    store = WireStore(tmp_path, guard=REDACTOR)
    with pytest.raises(LeakError, match="secret"):
        store.put_body(b'{"t": "' + SESSION.lower().encode() + b'"}')
    assert list(tmp_path.rglob("*.gz")) == []


def test_a_guarded_store_writes_a_clean_cassette(tmp_path: Path) -> None:
    store = WireStore(tmp_path, guard=REDACTOR)
    store.write_cassette(_cassette('{"searchName": "GenesByTaxon"}'))
    assert store.read_cassette("feature@plasmodb/a.spec.ts/one-1") is not None


def test_every_cookie_pair_loses_its_value() -> None:
    redacted = REDACTOR.body(b"Cookie: theme=dark; lang=en; JSESSIONID=abc")
    assert redacted == (
        b"Cookie: theme=wire-redacted; lang=wire-redacted; JSESSIONID=wire-redacted"
    )


@pytest.mark.parametrize(
    "body",
    [
        b'{"n": "researcher.one%40example.org"}',
        b'{"n": "researcher.one\\u0040example.org"}',
        b'{"n": "LOVELACE"}',
        b'{"n": "ana&#108;ytical engines"}',
        b'{"n": "k3y\\/v4lue+tail=="}',
        b'{"n": "k3y%2fv4lue%2btail%3d%3d"}',
        b'{"step": 13765432101}',
    ],
)
def test_the_guard_reads_every_encoding(body: bytes) -> None:
    assert GUARD.leaks(body) != []


@pytest.mark.parametrize(
    "body", [*VARIANTS, b'{"v": "&#x6b;&#x33;&#x79;&#x2f;v4lue+tail=="}']
)
def test_a_recording_of_each_variant_is_redacted_or_refused(
    tmp_path: Path, body: bytes
) -> None:
    store = WireStore(tmp_path, guard=GUARD)
    try:
        sha = store.put_body(REDACTOR.body(body))
    except LeakError:
        return
    assert GUARD.leaks(store.read_body(sha)) == []


def test_a_watched_secret_is_refused_but_not_redacted() -> None:
    guard = Redactor(IDENTITY, secrets=[SESSION], watched=["opaque-token-value"])
    body = b'{"a": "' + SESSION.encode() + b'", "b": "opaque-token-value"}'

    assert guard.body(body) == b'{"a": "wire-redacted", "b": "opaque-token-value"}'
    assert guard.leaks(b'{"b": "Opaque-Token-Value"}') == ["secret"]


def test_a_field_that_ends_in_authorization_is_kept() -> None:
    body = (
        b'{"perDataset":{"DS_1":{"actionAuthorization":{"studyMetadata":true}}},"n":1}'
    )

    assert REDACTOR.body(body) == body


def test_an_authorization_object_keeps_the_body_after_it() -> None:
    body = b'{"authorization":{"studyMetadata":true},"after":1}'

    redacted = REDACTOR.body(body)

    assert redacted.endswith(b',"after":1}')


def test_an_authorization_value_or_header_is_still_redacted() -> None:
    assert (
        REDACTOR.body(b'{"Authorization": "opaque-token-value"}')
        == b'{"Authorization": "wire-redacted"}'
    )
    assert (
        REDACTOR.body(b"Authorization: Bearer opaque-token-value\r\nX: 1")
        == b'Authorization: "wire-redacted"\r\nX: 1'
    )
