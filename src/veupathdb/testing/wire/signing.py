from __future__ import annotations

import json
from typing import cast

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm
from pydantic import BaseModel, ConfigDict, PrivateAttr, ValidationError

from veupathdb.json_types import JSONObject

ALGORITHM = "ES512"
CASSETTE_CLAIM = "e2e_cassette"
CASE_CLAIM = "bench_case"
_KEY_ID = "wire"


class TokenClaims(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    is_guest: bool = True
    e2e_cassette: str | None = None
    bench_case: str | None = None
    _malformed: str | None = PrivateAttr(default=None)

    @classmethod
    def malformed(cls, error: ValidationError) -> TokenClaims:
        claims = cls()
        names = sorted({str(problem["loc"][0]) for problem in error.errors()})
        claims._malformed = f"claims of the wrong type: {', '.join(names)}"
        return claims

    def unclaimed(self) -> bool:
        return self._malformed is None and self.is_guest and self.bench_case is None

    def refusal(self) -> str | None:
        if self._malformed is not None:
            return self._malformed
        if self.bench_case is None:
            return None
        if self.e2e_cassette is not None:
            return "a case claim beside a cassette claim"
        if self.is_guest:
            return "a case claim on a guest token"
        return None


def _jwk(key: ec.EllipticCurvePrivateKey | ec.EllipticCurvePublicKey) -> JSONObject:
    jwk = cast("JSONObject", json.loads(ECAlgorithm.to_jwk(key)))
    return {**jwk, "kid": _KEY_ID, "alg": ALGORITHM, "use": "sig"}


class SigningKey:
    def __init__(self, key: ec.EllipticCurvePrivateKey) -> None:
        self._key = key

    @classmethod
    def generate(cls) -> SigningKey:
        return cls(ec.generate_private_key(ec.SECP521R1()))

    def jwks(self) -> JSONObject:
        return {"keys": [_jwk(self._key.public_key())]}

    def private_jwk(self) -> JSONObject:
        return _jwk(self._key)

    def sign(self, claims: JSONObject) -> str:
        return jwt.encode(claims, self._key, algorithm=ALGORITHM)


def token_claims(token: str) -> TokenClaims | None:
    try:
        payload = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError:
        return None
    try:
        return TokenClaims.model_validate(payload)
    except ValidationError as error:
        return TokenClaims.malformed(error)
