"""Write the Google sign-in settings for dev and prod from Google's client file (ADR-0028).

    python infra/google_tfvars.py            # reads infra/build/google_client.json

Google's "Download JSON" on the client page gives ``{"web": {"client_id", "client_secret", ...}}``.
This writes ``google_client_id`` and ``google_client_secret`` into
``infra/envs/dev/google.auto.tfvars`` and ``infra/envs/prod/google.auto.tfvars``. Terraform
reads any ``*.auto.tfvars`` in the folder by itself. All three files are git-ignored.

It prints only "wrote <path>", never the values. Standard library only.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

INFRA = Path(__file__).resolve().parent
CLIENT = INFRA / "build" / "google_client.json"
TARGETS = [INFRA / "envs" / "dev" / "google.auto.tfvars", INFRA / "envs" / "prod" / "google.auto.tfvars"]


def read_client(path: Path) -> tuple[str, str]:
    """The client id and secret from Google's file. Errors name the key, never a value."""
    data = json.loads(path.read_text(encoding="utf-8"))
    web = data.get("web") if isinstance(data, dict) else None
    if not isinstance(web, dict):
        raise ValueError(f"{path.name}: no \"web\" client in it (a Web application client is needed)")
    values = []
    for key in ("client_id", "client_secret"):
        value = web.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{path.name}: web.{key} is missing or empty")
        values.append(value.strip())
    return values[0], values[1]


def tfvars(client_id: str, client_secret: str) -> str:
    """HCL text. json.dumps gives a quoted, escaped string that HCL reads the same way; "${"
    and "%{" are doubled so HCL never reads them as a template."""
    def hcl(s: str) -> str:
        return json.dumps(s).replace("${", "$${").replace("%{", "%%{")
    return ("# Written by infra/google_tfvars.py from infra/build/google_client.json. Git-ignored.\n"
            f"google_client_id     = {hcl(client_id)}\n"
            f"google_client_secret = {hcl(client_secret)}\n")


def write_all(client: Path = CLIENT, targets: list[Path] = TARGETS) -> list[Path]:
    text = tfvars(*read_client(client))
    for t in targets:
        t.parent.mkdir(parents=True, exist_ok=True)
        t.write_text(text, encoding="utf-8", newline="\n")
        print(f"wrote {t}")
    return targets


def main() -> int:
    if not CLIENT.is_file():
        print(f"missing {CLIENT}: download the client JSON from Google's Clients page and save it there")
        return 1
    try:
        write_all()
    except ValueError as e:
        print(e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
