"""Local sign-in: an RSA key made on this machine, and Cognito-shaped tokens signed with it.

    keys = DevKeys()                                   # a new key pair, in memory
    keys.agent_token("local-agent", ["local-demand/review.request"])
    keys.user_token("local-web", sub="alice", groups=["demand-planner"])
    TokenVerifier(keys.issuer, "local-agent", key_for=keys.key_for)   # verifies them

For the tests, the eval and local mode (``python -m demand_agent``) only. The tokens have the
same claims as Cognito's (``token_use``, ``client_id``, ``scope``, ``cognito:groups``) and go
through the same ``TokenVerifier`` as in the cloud; only the key is different. Nothing here
can run in AWS Lambda: importing it there raises, so a cloud function can never be signed
into with a key from a laptop.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

from demand_agent.config import refuse_in_lambda

refuse_in_lambda("demand_agent.devkeys")

LOCAL_ISSUER = "https://local.demand-agent.invalid"
KID = "local-dev-1"


class DevKeys:
    def __init__(self, issuer: str = LOCAL_ISSUER, private_pem: bytes | None = None) -> None:
        refuse_in_lambda("DevKeys")
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa

        self.issuer = issuer.rstrip("/")
        if private_pem is None:
            self._key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        else:
            self._key = serialization.load_pem_private_key(private_pem, password=None)
        self.public = self._key.public_key()

    def key_for(self, token: str) -> Any:
        """``TokenVerifier``'s key lookup: this machine's public key, whatever the token says."""
        return self.public

    def sign(self, claims: dict[str, Any]) -> str:
        import jwt
        return jwt.encode(claims, self._key, algorithm="RS256", headers={"kid": KID})

    def _base(self, ttl: int) -> dict[str, Any]:
        now = int(time.time())
        return {"iss": self.issuer, "iat": now, "exp": now + ttl, "jti": uuid.uuid4().hex}

    def agent_token(self, client_id: str, scopes: list[str], ttl: int = 3600,
                    **override: Any) -> str:
        """An access token from the client-credentials grant (as Cognito issues it)."""
        claims = {**self._base(ttl), "sub": client_id, "client_id": client_id,
                  "token_use": "access", "scope": " ".join(scopes), "version": 2}
        return self.sign({**claims, **override})

    def user_token(self, client_id: str, sub: str, groups: list[str] | tuple[str, ...] = (),
                   ttl: int = 3600, **override: Any) -> str:
        """A signed-in person's access token (as Cognito issues it to the web client)."""
        claims = {**self._base(ttl), "sub": sub, "client_id": client_id, "token_use": "access",
                  "username": sub, "scope": "openid email", "cognito:groups": list(groups)}
        return self.sign({**claims, **override})

    def private_pem(self) -> bytes:
        from cryptography.hazmat.primitives import serialization
        return self._key.private_bytes(serialization.Encoding.PEM,
                                       serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption())

    def save(self, path: Path, **about: Any) -> None:
        """The private key and the local client ids, so a local caller can mint tokens."""
        path.write_text(json.dumps({"issuer": self.issuer, "kid": KID,
                                    "private_key_pem": self.private_pem().decode(), **about},
                                   indent=1), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> tuple[DevKeys, dict[str, Any]]:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(data["issuer"], data["private_key_pem"].encode()), data
