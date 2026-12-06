import json
from collections.abc import Iterator
from pathlib import Path

import jwt
import pytest
from mitmproxy import connection, http
from mitmproxy.proxy.server_hooks import ServerConnectionHookData
from tests.unit.wire._flows import answer, answered_json, flow
from tests.unit.wire.bench._wire import PLASMO, SERVICE, TOXO, USER, Recorder

from veupathdb.json_types import JSONObject
from veupathdb.testing import QA_SITES_FILE
from veupathdb.testing.wire import FAKE_USER_ID, WireStore
from veupathdb.testing.wire.__main__ import main
from veupathdb.testing.wire.addon import cassette_email
from veupathdb.testing.wire.bench.answer import addon as answer_addon
from veupathdb.testing.wire.bench.answer.addon import AnswerAddon
from veupathdb.testing.wire.bench.answer.model import (
    STEP_ID_BASE,
    STRATEGY_ID_BASE,
    AnswerRequest,
    CaseState,
)
from veupathdb.testing.wire.bench.answer.route import FAMILIES, family_of
from veupathdb.testing.wire.bench.snapshot import Snapshot, write_snapshot
from veupathdb.testing.wire.serve import UpstreamFence, proxy_master
from veupathdb.testing.wire.signing import CASE_CLAIM

CATALOG = f"{SERVICE}/record-types/transcript/searches"
BASKET = f"{USER}/baskets"
STEPS = f"{USER}/steps"
OAUTH = "https://auth.wire.test"
HOSTS = frozenset({PLASMO, TOXO})
CASE = "case-1"
OTHER = "case-2"


@pytest.fixture
def snapshot(tmp_path: Path) -> Iterator[Snapshot]:
    store = WireStore(tmp_path / "wire")
    wire = Recorder(store)
    wire.add("GET", CATALOG, response=[{"urlSegment": "GenesByTaxon"}])
    wire.cassette()
    write_snapshot([store], PLASMO, tmp_path / "snap", assume_build=72)
    with Snapshot(tmp_path / "snap") as opened:
        yield opened


@pytest.fixture
def addon(snapshot: Snapshot) -> AnswerAddon:
    return AnswerAddon(snapshot, HOSTS, oauth_url=OAUTH)


def _control(
    addon: AnswerAddon, method: str, route: str, payload: object | None = None
) -> http.HTTPFlow:
    body = json.dumps(payload).encode() if payload is not None else b""
    made = flow(method, f"http://localhost:8080/__bench/{route}", body)
    addon.request(made)
    return made


def _claims(**extra: object) -> JSONObject:
    claims: JSONObject = {"sub": "bench", "is_guest": False, "exp": 4102444800}
    for name, value in extra.items():
        claims[name] = str(value)
    return claims


def _token(addon: AnswerAddon, case: str | None) -> dict[str, str]:
    claims = _claims() if case is None else _claims(**{CASE_CLAIM: case})
    return {"cookie": f"Authorization={addon.key.sign(claims)}"}


def _send(
    addon: AnswerAddon,
    method: str,
    path: str,
    headers: dict[str, str] | None,
    body: bytes = b"",
    host: str = PLASMO,
) -> http.HTTPFlow:
    made = flow(method, f"https://{host}{path}", body, headers)
    addon.request(made)
    return made


def _begun(addon: AnswerAddon, *cases: str) -> None:
    for case in cases:
        assert answer(_control(addon, "POST", "begin", {"case": case})).status_code == (
            200
        )


def _end(addon: AnswerAddon, case: str) -> object:
    return answered_json(_control(addon, "POST", "end", {"case": case}))


def _miss(made: http.HTTPFlow) -> object:
    assert answer(made).status_code == 418
    assert answer(made).headers["X-Bench-Miss"] == "1"
    return answered_json(made)


def test_a_keyed_request_is_answered_from_the_snapshot(addon: AnswerAddon) -> None:
    _begun(addon, CASE)

    made = _send(addon, "GET", CATALOG, _token(addon, CASE))

    assert answer(made).status_code == 200
    assert answered_json(made) == [{"urlSegment": "GenesByTaxon"}]
    assert _end(addon, CASE) == {
        "case": CASE,
        "misses": [],
        "halted": 0,
        "answered": {"keyed": 1},
    }


def test_an_unknown_shape_misses_and_halts_the_case(addon: AnswerAddon) -> None:
    _begun(addon, CASE)

    missed = _send(addon, "GET", BASKET, _token(addon, CASE))
    after = _send(addon, "GET", CATALOG, _token(addon, CASE))

    first = {
        "case": CASE,
        "method": "GET",
        "host": PLASMO,
        "path": BASKET,
        "shape": "GET /users/{u}/baskets",
        "family": None,
        "reason": "unknown shape",
    }
    assert _miss(missed) == {"benchMiss": True, **first}
    assert _miss(after) == {
        "benchMiss": True,
        **first,
        "path": CATALOG,
        "shape": "GET /record-types/{rt}/searches",
        "family": "keyed",
        "reason": "halted",
    }
    assert _end(addon, CASE) == {
        "case": CASE,
        "misses": [first],
        "halted": 1,
        "answered": {},
    }


def test_an_unrecorded_keyed_request_is_a_keyed_miss(addon: AnswerAddon) -> None:
    _begun(addon, CASE)

    made = _send(addon, "GET", f"{CATALOG}/GenesByTaxon", _token(addon, CASE))

    assert _miss(made) == {
        "benchMiss": True,
        "case": CASE,
        "method": "GET",
        "host": PLASMO,
        "path": f"{CATALOG}/GenesByTaxon",
        "shape": "GET /record-types/{rt}/searches/{s}",
        "family": "keyed",
        "reason": "unrecorded key",
    }


def test_two_cases_do_not_share_a_halt(addon: AnswerAddon) -> None:
    _begun(addon, CASE, OTHER)

    _send(addon, "GET", BASKET, _token(addon, CASE))
    made = _send(addon, "GET", CATALOG, _token(addon, OTHER))

    assert answer(made).status_code == 200
    assert _end(addon, OTHER) == {
        "case": OTHER,
        "misses": [],
        "halted": 0,
        "answered": {"keyed": 1},
    }


def test_begin_starts_a_halted_case_anew(addon: AnswerAddon) -> None:
    _begun(addon, CASE)
    _send(addon, "GET", BASKET, _token(addon, CASE))

    _begun(addon, CASE)
    made = _send(addon, "GET", CATALOG, _token(addon, CASE))

    assert answer(made).status_code == 200


def test_a_token_without_a_case_claim_is_refused(addon: AnswerAddon) -> None:
    made = _send(addon, "GET", CATALOG, _token(addon, None))

    assert _miss(made) == {
        "benchMiss": True,
        "case": None,
        "method": "GET",
        "host": PLASMO,
        "path": CATALOG,
        "shape": "GET /record-types/{rt}/searches",
        "family": None,
        "reason": "no case claim",
    }


def test_a_token_with_a_case_and_a_cassette_is_refused(addon: AnswerAddon) -> None:
    _begun(addon, CASE)
    claims = _claims(**{CASE_CLAIM: CASE, "e2e_cassette": "f/a.spec.ts/one"})
    headers = {"cookie": f"Authorization={addon.key.sign(claims)}"}

    made = _send(addon, "GET", CATALOG, headers)

    assert _miss(made) == {
        "benchMiss": True,
        "case": None,
        "method": "GET",
        "host": PLASMO,
        "path": CATALOG,
        "shape": "GET /record-types/{rt}/searches",
        "family": None,
        "reason": "a case claim beside a cassette claim",
    }


def test_a_replay_token_is_refused_for_want_of_a_case(addon: AnswerAddon) -> None:
    claims = _claims(e2e_cassette="f/a.spec.ts/one")
    headers = {"cookie": f"Authorization={addon.key.sign(claims)}"}

    missed = _miss(_send(addon, "GET", CATALOG, headers))

    assert isinstance(missed, dict)
    assert missed["reason"] == "no case claim"


def test_a_case_never_begun_is_refused(addon: AnswerAddon) -> None:
    made = _send(addon, "GET", CATALOG, _token(addon, CASE))

    assert _miss(made) == {
        "benchMiss": True,
        "case": CASE,
        "method": "GET",
        "host": PLASMO,
        "path": CATALOG,
        "shape": "GET /record-types/{rt}/searches",
        "family": None,
        "reason": "case not begun",
    }


def test_a_request_without_a_token_reads_only_keyed_answers(
    addon: AnswerAddon,
) -> None:
    read = _send(addon, "GET", CATALOG, None)
    write = _send(addon, "POST", STEPS, None, b"{}")

    assert answer(read).status_code == 200
    assert _miss(write) == {
        "benchMiss": True,
        "case": None,
        "method": "POST",
        "host": PLASMO,
        "path": STEPS,
        "shape": "POST /users/{u}/steps",
        "family": "state",
        "reason": "outside the keyed family without a case",
    }
    health = answered_json(_control(addon, "GET", "health"))
    assert health == {
        "mode": "answer",
        "snapshot": addon.snapshot.manifest.sha,
        "tokenless": {"keyed": 1},
        "caseless": [
            {
                "case": None,
                "method": "POST",
                "host": PLASMO,
                "path": STEPS,
                "shape": "POST /users/{u}/steps",
                "family": "state",
                "reason": "outside the keyed family without a case",
            }
        ],
    }


def test_a_state_write_it_cannot_judge_and_computed_miss(
    addon: AnswerAddon,
) -> None:
    _begun(addon, CASE, OTHER)

    state = _send(addon, "POST", STEPS, _token(addon, CASE), b"{}")
    computed = _send(
        addon, "POST", f"{STEPS}/7/reports/standard", _token(addon, OTHER), b"{}"
    )

    state_miss = _miss(state)
    computed_miss = _miss(computed)
    assert isinstance(state_miss, dict)
    assert isinstance(computed_miss, dict)
    assert (state_miss["family"], state_miss["reason"]) == (
        "state",
        "a body the state family cannot judge: Field required",
    )
    assert (computed_miss["family"], computed_miss["reason"]) == (
        "computed",
        "step 7 is not in the case",
    )


def test_a_seed_the_state_family_cannot_apply_halts_the_case(
    addon: AnswerAddon,
) -> None:
    seed = {
        "seq": 0,
        "host": PLASMO,
        "method": "GET",
        "path": f"{USER}/strategies",
        "credential": "registered",
        "epoch": 0,
        "status": 200,
    }
    begun = _control(addon, "POST", "begin", {"case": CASE, "seed": [seed]})

    assert answered_json(begun) == {
        "case": CASE,
        "miss": {
            "case": CASE,
            "method": "GET",
            "host": PLASMO,
            "path": f"{USER}/strategies",
            "shape": "GET /users/{u}/strategies",
            "family": "state",
            "reason": "the seed is not in the snapshot's recordings",
        },
    }
    made = _send(addon, "GET", CATALOG, _token(addon, CASE))
    assert _miss(made) == {
        "benchMiss": True,
        "case": CASE,
        "method": "GET",
        "host": PLASMO,
        "path": CATALOG,
        "shape": "GET /record-types/{rt}/searches",
        "family": "keyed",
        "reason": "halted",
    }


def test_the_current_user_is_the_cases_own(addon: AnswerAddon) -> None:
    _begun(addon, CASE)

    made = _send(addon, "GET", f"{SERVICE}/users/current", _token(addon, CASE))

    body = answered_json(made)
    assert isinstance(body, dict)
    assert (body["id"], body["email"], body["isGuest"]) == (
        FAKE_USER_ID,
        cassette_email(CASE),
        False,
    )


def test_a_host_off_the_fence_is_refused(addon: AnswerAddon) -> None:
    made = _send(addon, "GET", "/", _token(addon, CASE), host="example.org")

    missed = _miss(made)
    assert isinstance(missed, dict)
    assert (missed["host"], missed["reason"]) == ("example.org", "host")


def test_the_jwks_is_answered_on_the_oauth_host(addon: AnswerAddon) -> None:
    made = flow("GET", f"{OAUTH}/jwks")
    addon.request(made)

    assert answered_json(made) == addon.key.jwks()


def test_the_signing_key_route_gives_a_key_the_runner_signs_with(
    addon: AnswerAddon,
) -> None:
    _begun(addon, CASE)
    jwk = answer(_control(addon, "GET", "signing-key")).content or b""
    private = jwt.PyJWK.from_json(jwk.decode())
    token = jwt.encode(_claims(**{CASE_CLAIM: CASE}), private, algorithm="ES512")

    made = _send(addon, "GET", CATALOG, {"cookie": f"Authorization={token}"})

    assert answer(made).status_code == 200
    end = _end(addon, CASE)
    assert isinstance(end, dict)
    assert end["answered"] == {"keyed": 1}


def test_an_unknown_control_route_is_a_404(addon: AnswerAddon) -> None:
    assert answer(_control(addon, "GET", "nowhere")).status_code == 404


def test_the_end_of_a_case_never_begun_is_a_404(addon: AnswerAddon) -> None:
    assert answer(_control(addon, "POST", "end", {"case": CASE})).status_code == 404


def test_each_class_routes_to_its_family() -> None:
    def routed(method: str, path: str) -> str | None:
        return family_of(
            AnswerRequest(host=PLASMO, method=method, path=path, query=(), body=b"")
        )

    assert routed("GET", CATALOG) == "keyed"
    assert routed("POST", STEPS) == "state"
    assert routed("POST", f"{STEPS}/7/reports/standard") == "computed"
    assert routed("GET", BASKET) is None


def test_a_case_counts_ids_from_a_fixed_base() -> None:
    one, two = CaseState(CASE), CaseState(OTHER)

    assert [one.step_ids.next(), one.step_ids.next()] == [
        STEP_ID_BASE,
        STEP_ID_BASE + 1,
    ]
    assert one.strategy_ids.next() == STRATEGY_ID_BASE
    assert two.step_ids.next() == STEP_ID_BASE


def test_an_answering_proxy_takes_no_upstream(
    addon: AnswerAddon, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="takes no upstream"):
        proxy_master(addon, "127.0.0.1", 0, tmp_path / "ca", "http://127.0.0.1:1")


def test_serve_answer_needs_a_snapshot(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="--snapshot"):
        main(
            [
                "serve",
                "--mode=answer",
                f"--sites={QA_SITES_FILE}",
                "--host=127.0.0.1",
                f"--confdir={tmp_path / 'ca'}",
            ]
        )


def test_serve_answer_opens_the_snapshot(snapshot: Snapshot, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="takes no upstream"):
        main(
            [
                "serve",
                "--mode=answer",
                f"--snapshot={snapshot.root}",
                f"--sites={QA_SITES_FILE}",
                "--host=127.0.0.1",
                f"--confdir={tmp_path / 'ca'}",
                "--upstream=http://127.0.0.1:1",
            ]
        )


def test_serve_replay_still_needs_a_wire(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="--wire"):
        main(
            [
                "serve",
                "--mode=replay",
                f"--sites={QA_SITES_FILE}",
                "--host=127.0.0.1",
                f"--confdir={tmp_path / 'ca'}",
            ]
        )


def test_a_guest_token_with_a_case_claim_is_refused(addon: AnswerAddon) -> None:
    _begun(addon, CASE)
    claims: JSONObject = {"sub": "bench", "exp": 4102444800, CASE_CLAIM: CASE}
    headers = {"cookie": f"Authorization={addon.key.sign(claims)}"}

    missed = _miss(_send(addon, "GET", CATALOG, headers))

    assert isinstance(missed, dict)
    assert (missed["case"], missed["reason"]) == (
        None,
        "a case claim on a guest token",
    )


def test_a_caseless_miss_halts_every_open_case(addon: AnswerAddon) -> None:
    _begun(addon, CASE, OTHER)
    path = f"{CATALOG}/GenesByTaxon"

    missed = _miss(_send(addon, "GET", path, None))
    after = _send(addon, "GET", CATALOG, _token(addon, OTHER))

    caseless = {
        "case": None,
        "method": "GET",
        "host": PLASMO,
        "path": path,
        "shape": "GET /record-types/{rt}/searches/{s}",
        "family": "keyed",
        "reason": "unrecorded key",
    }
    assert missed == {"benchMiss": True, **caseless}
    unattributed = {**caseless, "reason": "unattributed: unrecorded key"}
    assert _end(addon, CASE) == {
        "case": CASE,
        "misses": [{**unattributed, "case": CASE}],
        "halted": 0,
        "answered": {},
    }
    assert answer(after).status_code == 418
    assert _end(addon, OTHER) == {
        "case": OTHER,
        "misses": [{**unattributed, "case": OTHER}],
        "halted": 1,
        "answered": {},
    }
    health = answered_json(_control(addon, "GET", "health"))
    assert isinstance(health, dict)
    assert health["caseless"] == [caseless]


def test_a_case_miss_halts_no_other_case(addon: AnswerAddon) -> None:
    _begun(addon, CASE, OTHER)

    _send(addon, "GET", CATALOG, _token(addon, "never-begun"))

    assert answer(_send(addon, "GET", CATALOG, _token(addon, CASE))).status_code == (
        200
    )


def test_a_site_outside_the_snapshot_is_a_miss_before_routing(
    addon: AnswerAddon,
) -> None:
    _begun(addon, CASE)
    path = "/toxo.qa/service/record-types/transcript/searches"

    missed = _miss(_send(addon, "GET", path, _token(addon, CASE), host=TOXO))

    assert missed == {
        "benchMiss": True,
        "case": CASE,
        "method": "GET",
        "host": TOXO,
        "path": path,
        "shape": "GET /record-types/{rt}/searches",
        "family": None,
        "reason": "host outside the snapshot",
    }
    assert answer(_send(addon, "GET", CATALOG, _token(addon, CASE))).status_code == (
        418
    )


def test_the_openai_host_is_a_host_miss(addon: AnswerAddon) -> None:
    made = _send(addon, "POST", "/v1/responses", None, b"{}", host="api.openai.com")

    missed = _miss(made)
    assert isinstance(missed, dict)
    assert (missed["host"], missed["reason"]) == ("api.openai.com", "host")


def test_an_error_in_a_family_halts_its_case_and_sends_nothing_upstream(
    addon: AnswerAddon, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(request: AnswerRequest, case: CaseState, snapshot: Snapshot) -> None:
        raise KeyError(request.path)

    monkeypatch.setattr(answer_addon, "FAMILIES", {**FAMILIES, "keyed": broken})
    _begun(addon, CASE, OTHER)

    made = _send(addon, "GET", CATALOG, _token(addon, CASE))

    assert _miss(made) == {
        "benchMiss": True,
        "case": CASE,
        "method": "GET",
        "host": PLASMO,
        "path": CATALOG,
        "shape": "GET /record-types/{rt}/searches",
        "family": None,
        "reason": "proxy error: KeyError",
    }
    assert _end(addon, OTHER) == {
        "case": OTHER,
        "misses": [],
        "halted": 0,
        "answered": {},
    }


def test_an_error_without_a_case_halts_every_open_case(
    addon: AnswerAddon, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(request: AnswerRequest, case: CaseState, snapshot: Snapshot) -> None:
        raise ValueError(request.path)

    monkeypatch.setattr(answer_addon, "FAMILIES", {**FAMILIES, "keyed": broken})
    _begun(addon, CASE)

    made = _send(addon, "GET", CATALOG, None)

    missed = _miss(made)
    assert isinstance(missed, dict)
    assert missed["reason"] == "proxy error: ValueError"
    ended = _end(addon, CASE)
    assert isinstance(ended, dict)
    assert [miss["reason"] for miss in ended["misses"]] == [
        "unattributed: proxy error: ValueError"
    ]


def test_a_step_id_that_is_not_a_number_is_refused_at_admission(
    addon: AnswerAddon,
) -> None:
    _begun(addon, CASE)

    made = _send(
        addon,
        "POST",
        f"{STEPS}/abc/reports/standard",
        _token(addon, CASE),
        b'{"reportConfig": {}}',
    )

    missed = _miss(made)
    assert isinstance(missed, dict)
    assert missed["reason"] == "id abc is not a number"


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        (
            "/plasmo.qa/service/users/12345/steps/200000001/reports/standard",
            "user 12345 is not the bench user",
        ),
        (
            f"{STEPS}/200000001/reports/standard?foo=bar",
            "a query on a computed request",
        ),
    ],
)
def test_a_computed_request_for_another_user_or_with_a_query_is_refused(
    addon: AnswerAddon, path: str, reason: str
) -> None:
    _begun(addon, CASE)

    made = _send(addon, "POST", path, _token(addon, CASE), b'{"reportConfig": {}}')

    missed = _miss(made)
    assert isinstance(missed, dict)
    assert missed["reason"] == reason


def test_a_control_body_the_bench_cannot_read_is_refused(addon: AnswerAddon) -> None:
    made = _control(addon, "POST", "begin", {"nope": 1})

    assert answer(made).status_code == 400
    refused = answered_json(made)
    assert isinstance(refused, dict)
    assert str(refused["error"]).startswith("a control body the bench cannot read")


async def test_an_offline_proxy_refuses_every_upstream_connection(
    addon: AnswerAddon, tmp_path: Path
) -> None:
    master = proxy_master(addon, "127.0.0.1", 0, tmp_path / "ca")
    (fence,) = [one for one in master.addons.chain if isinstance(one, UpstreamFence)]
    server = connection.Server(address=(PLASMO, 443))
    data = ServerConnectionHookData(
        server=server,
        client=connection.Client(
            peername=("127.0.0.1", 1), sockname=("127.0.0.1", 2), timestamp_start=0.0
        ),
    )

    fence.server_connect(data)

    assert server.error == "a proxy in answer mode reaches no site"


def test_a_definition_of_a_search_over_the_account_is_a_miss(
    addon: AnswerAddon,
) -> None:
    _begun(addon, CASE)

    made = _send(
        addon, "GET", f"{CATALOG}/GenesByDESeqUserDataset", _token(addon, CASE)
    )

    missed = _miss(made)
    assert isinstance(missed, dict)
    assert missed["reason"] == (
        "search GenesByDESeqUserDataset reads the account's basket or datasets"
    )


def test_the_eda_permissions_are_case_state(addon: AnswerAddon) -> None:
    assert (
        family_of(
            AnswerRequest(
                host=PLASMO, method="GET", path="/eda/permissions", query=(), body=b""
            )
        )
        == "state"
    )


def test_a_token_with_malformed_claims_halts_every_open_case(
    addon: AnswerAddon,
) -> None:
    _control(addon, "POST", "begin", {"case": CASE})
    bad = addon.key.sign(
        {"sub": "b", "is_guest": "maybe", CASE_CLAIM: CASE, "exp": 4102444800}
    )

    made = _send(addon, "GET", CATALOG, {"cookie": f"Authorization={bad}"})
    caseless = {
        "case": None,
        "method": "GET",
        "host": PLASMO,
        "path": CATALOG,
        "shape": "GET /record-types/{rt}/searches",
        "family": None,
        "reason": "claims of the wrong type: is_guest",
    }

    assert _miss(made) == {"benchMiss": True, **caseless}
    assert _end(addon, CASE) == {
        "case": CASE,
        "misses": [
            {
                **caseless,
                "case": CASE,
                "reason": "unattributed: claims of the wrong type: is_guest",
            }
        ],
        "halted": 0,
        "answered": {},
    }
