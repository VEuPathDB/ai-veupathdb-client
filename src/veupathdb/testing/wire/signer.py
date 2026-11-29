from __future__ import annotations

import httpx

from veupathdb.wdk.auth_login import extract_auth_cookie


class PasswordSigner:
    """Signs the test account in on one site and returns a new token each call."""

    def __init__(
        self, service_url: str, email: str, password: str, client: httpx.Client
    ) -> None:
        self._login = f"{service_url}/login"
        self._email = email
        self._password = password
        self._client = client

    def __call__(self) -> str:
        login = self._client.post(
            self._login,
            json={"email": self._email, "password": self._password, "redirectUrl": "/"},
        )
        self._client.cookies.clear()
        token = extract_auth_cookie(login.headers.get_list("set-cookie"))
        if token is None:
            msg = f"the login at {self._login} refused the test account ({login.status_code})"
            raise PermissionError(msg)
        return token
