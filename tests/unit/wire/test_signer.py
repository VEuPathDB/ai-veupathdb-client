import json

import httpx
import pytest

from veupathdb.testing.wire.signer import PasswordSigner
from veupathdb.testing.wire.signing import SigningKey

SERVICE = "https://qa.plasmodb.org/plasmo.qa/service"
KEY = SigningKey.generate()


def _site(tokens: list[str]) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        assert (request.method, str(request.url)) == ("POST", f"{SERVICE}/login")
        assert json.loads(request.content)["email"] == "tester@example.org"
        if not tokens:
            return httpx.Response(401)
        return httpx.Response(
            200, headers={"set-cookie": f"Authorization={tokens.pop(0)}; Path=/"}
        )

    return httpx.MockTransport(answer)


def _token(n: int) -> str:
    return KEY.sign({"sub": "1", "is_guest": False, "exp": 4102444800 + n})


def test_each_call_signs_in_again() -> None:
    first, second = _token(1), _token(2)
    client = httpx.Client(transport=_site([first, second]))
    signer = PasswordSigner(SERVICE, "tester@example.org", "pw", client)

    assert (signer(), signer()) == (first, second)


def test_a_refused_login_is_an_error() -> None:
    client = httpx.Client(transport=_site([]))
    signer = PasswordSigner(SERVICE, "tester@example.org", "pw", client)

    with pytest.raises(PermissionError, match="refused the test account"):
        signer()
