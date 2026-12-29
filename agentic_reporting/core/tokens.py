"""Verify a Cognito access token inside the service (ADR-0029).

    verifier = verifier_from_env()          # AUTH_ISSUER + AUTH_CLIENT_ID, else None
    claims = verifier.verify(token)         # raises NotSignedIn on any doubt

**Why the service checks the token itself.** On Lambda, API Gateway's JWT authorizer checks
the token before the request arrives. On ECS Fargate there is no API Gateway: a load
balancer passes the request straight in. One image runs in both places, so the image cannot
rely on a gateway being in front. It verifies every token the same way, everywhere. On
Lambda that makes two independent checks (defence in depth); on ECS it is the only one.

What is checked, all of it, or the request is refused:

* the signature (RS256), against Cognito's public keys (JWKS), fetched once and cached;
* ``iss`` is our user pool, ``client_id`` is our app client, ``exp`` is in the future;
* ``token_use`` is ``access``: an ID token has the same issuer and signature, and only this
  claim tells them apart (``identity.user_from_claims`` checks it again).

Cognito access tokens carry no ``aud`` claim (the app client is in ``client_id``), so the
audience check is the ``client_id`` comparison, not PyJWT's ``aud`` option.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any

from agentic_reporting.core.identity import NotSignedIn

LEEWAY_S = 30            # clock skew allowed between Cognito and this machine
ALGORITHMS = ["RS256"]   # Cognito signs with RS256; never accept "none" or HMAC


class TokenVerifier:
    """Checks a Cognito access token. ``key_for`` maps a token to its public key; by default
    it is PyJWT's JWKS client on ``<issuer>/.well-known/jwks.json`` (keys cached in memory)."""

    def __init__(self, issuer: str, client_id: str,
                 key_for: Callable[[str], Any] | None = None) -> None:
        if not issuer or not client_id:
            raise ValueError("issuer and client_id are both required")
        self.issuer, self.client_id = issuer.rstrip("/"), client_id
        if key_for is None:
            from jwt import PyJWKClient
            jwks = PyJWKClient(f"{self.issuer}/.well-known/jwks.json", cache_keys=True,
                               lifespan=3600, timeout=5)
            key_for = lambda token: jwks.get_signing_key_from_jwt(token).key  # noqa: E731
        self.key_for = key_for

    def verify(self, token: str | None) -> dict[str, Any]:
        import jwt
        if not token:
            raise NotSignedIn("no token")
        try:
            key = self.key_for(token)
            claims = jwt.decode(token, key, algorithms=ALGORITHMS, issuer=self.issuer,
                                leeway=LEEWAY_S, options={
                                    "require": ["exp", "iat", "iss", "sub", "token_use"],
                                    "verify_aud": False})   # access tokens have no aud
        except jwt.ExpiredSignatureError as e:
            raise NotSignedIn("token expired") from e
        except (jwt.PyJWTError, ValueError, KeyError) as e:
            raise NotSignedIn("token not valid") from e
        if claims.get("token_use") != "access":
            raise NotSignedIn("not an access token")
        if claims.get("client_id") != self.client_id:
            raise NotSignedIn("token for another app")
        return claims


def verifier_from_env() -> TokenVerifier | None:
    """The verifier for this deployment, or None when sign-in is not set up here."""
    issuer, client = os.environ.get("AUTH_ISSUER", ""), os.environ.get("AUTH_CLIENT_ID", "")
    return TokenVerifier(issuer, client) if issuer and client else None


def bearer(value: str | None) -> str | None:
    """The token in an ``Authorization`` header value, with or without the ``Bearer`` word."""
    if not isinstance(value, str):
        return None
    v = value.strip()
    scheme, _, rest = v.partition(" ")
    if scheme.lower() == "bearer":
        return rest.strip() or None
    return v or None
