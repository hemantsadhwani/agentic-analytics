"""Pinned Linux dependency sets for the two cloud artefacts, and a wheel check for each.

    python infra/linux_deps.py chat --check                  # the chat Lambda zip (arm64)
    python infra/linux_deps.py pipeline --check --write      # the pipeline image (arm64)
    python infra/linux_deps.py pipeline --check --arch x86_64

**Why this file exists.** ``pip install --platform manylinux..._aarch64`` downloads Linux
wheels on Windows, but pip still evaluates environment markers for *this* machine. ``mcp``
needs ``pywin32; sys_platform == "win32"``, so on Windows pip asks for pywin32 for Linux
and fails. So we resolve the dependency tree ourselves, with the markers of the Lambda
(Linux, CPython 3.12), and then install with ``--no-deps``.

**Where the versions come from.** Each package is pinned to the version installed in the
virtual environment that runs this script: the versions the test suite passed with. A
package Linux needs but this machine does not have (``gunicorn``, which MLflow wants only
off Windows) is pinned to the newest version pip finds within the asked range.

**The check.** ``--check`` downloads every pinned package as a binary wheel for Linux,
CPython 3.12 and the chosen CPU (``--only-binary=:all:``). A package with no such wheel
would have to be compiled inside the Docker build or the Lambda, which has no compiler: the
check names it, here, before anything is built in AWS.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
import zipfile
from importlib import metadata
from pathlib import Path

from packaging.markers import default_environment
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PY = "3.12"                      # the Lambda runtime and the pipeline base image

# What each artefact imports, as distribution names (the roots of the tree).
ROOTS = {
    # The chat Lambda: the chatbot's light core and the forecast MCP client (in-process).
    # opentelemetry-sdk (every artefact): tracing (ADR-0037); pure Python, loaded only when on.
    "chat": ["networkx", "pydantic", "pyyaml", "mcp", "jsonschema", "opentelemetry-sdk",
             # the web gate (ADR-0025): report runs and decisions, paused runs in DynamoDB
             "langgraph", "langgraph-checkpoint-aws",
             # the graph route (ADR-0030): the graph schema comes from the ontology (pure Python)
             "rdflib",
             # the sales warehouse (ADR-0050): SQL into Postgres's words, and the line to Aurora DSQL
             "sqlglot>=30,<31", "psycopg[binary]>=3.2,<4"],
    # The pipeline image: the [forecast] extra, plus the light core the pipeline imports
    # (agentic_reporting.data.query reads the warehouse; spec.py uses pydantic and yaml).
    # sagemaker-mlflow: lets MLflow take a SageMaker MLflow App ARN as its tracking URI.
    # The demand-planning agent (ADR-0036) runs this same image with its own two commands: the
    # official A2A SDK with its routes (a2a-sdk[fastapi]) and PyJWT to verify both tokens.
    "pipeline": ["pandas", "numpy", "statsforecast", "mlforecast", "lightgbm", "mlflow",
                 "sagemaker-mlflow", "networkx", "pydantic", "pyyaml",
                 "a2a-sdk[fastapi]", "pyjwt[crypto]", "opentelemetry-sdk",
                 # Document ingestion (ADR-0038) runs this image with its own command: pdfplumber
                 # (pdfminer.six) reads a PDF's text and tables, pypdfium2 renders pages and
                 # pictures. Pillow, cryptography and charset-normalizer were already pinned.
                 "pdfplumber", "pypdfium2",
                 # The sales warehouse (ADR-0050): the two writers and the readers in this image.
                 "sqlglot>=30,<31", "psycopg[binary]>=3.2,<4"],
    # The agent service image (ADR-0029): the chat set, plus the HTTP edge (FastAPI on uvicorn),
    # PyJWT to verify tokens in the service, and boto3 (a plain Python base image lacks it).
    # ag-ui-protocol: the AG-UI events and encoder of /api/agui (ADR-0031); without it those
    # two routes answer 503 and nothing else changes.
    "service": ["networkx", "pydantic", "pyyaml", "mcp", "jsonschema", "langgraph",
                "langgraph-checkpoint-aws", "fastapi", "uvicorn[standard]", "pyjwt[crypto]", "boto3",
                "rdflib", "ag-ui-protocol",
                # the A2A client of the demand-planning agent (ADR-0036): plain HTTP+JSON
                "httpx", "opentelemetry-sdk",
                # the sales warehouse (ADR-0050), as in the chat set
                "sqlglot>=30,<31", "psycopg[binary]>=3.2,<4"],
}
# The Lambda Python runtime and its base image already have these; packing a second copy
# would only add size (and could shadow the runtime's own version).
PROVIDED = {"boto3", "botocore", "s3transfer", "jmespath"}
# Per artefact: the service image starts from plain python:3.12-slim, which provides nothing.
PROVIDED_BY = {"chat": PROVIDED, "pipeline": PROVIDED, "service": frozenset()}
# Amazon Linux 2023 (the Lambda Python 3.12 runtime and base image) has glibc 2.34, so any
# manylinux wheel built for glibc 2.17 to 2.34 runs there. pip does not widen a --platform
# tag by itself, so every glibc version is listed.
GLIBC = range(34, 16, -1)
PLATFORMS = {arch: [f"manylinux_2_{m}_{cpu}" for m in GLIBC] + [f"manylinux2014_{cpu}"]
             for arch, cpu in (("arm64", "aarch64"), ("x86_64", "x86_64"))}
# Watched by hand: compiled code with a history of missing ARM wheels.
RISKY = ["numba", "llvmlite", "lightgbm", "statsforecast", "coreforecast", "pyarrow", "scipy",
         "scikit-learn", "pydantic-core", "rpds-py", "cryptography"]
_WHEEL = re.compile(r"^(?P<name>[^-]+)-(?P<ver>[^-]+)-")


def linux_env(arch: str) -> dict[str, str]:
    """Marker values of the Lambda: Linux, CPython 3.12, the chosen CPU."""
    env = dict(default_environment())
    env.update(sys_platform="linux", platform_system="Linux", os_name="posix",
               platform_machine="aarch64" if arch == "arm64" else "x86_64",
               python_version=PY, python_full_version=f"{PY}.0", implementation_name="cpython",
               platform_python_implementation="CPython", platform_release="", platform_version="")
    return env


def _applies(req: Requirement, env: dict[str, str], extras: set[str]) -> bool:
    if req.marker is None:
        return True
    return any(req.marker.evaluate({**env, "extra": e}) for e in (extras or {""}))


def _wheel_requires(wheel: Path) -> list[str]:
    """``Requires-Dist`` lines from a wheel's METADATA (for a package not installed here)."""
    with zipfile.ZipFile(wheel) as z:
        meta = next(n for n in z.namelist() if n.endswith(".dist-info/METADATA"))
        text = z.read(meta).decode("utf-8")
    return [line.split(":", 1)[1].strip() for line in text.splitlines()
            if line.startswith("Requires-Dist:")]


def closure(roots: list[str], arch: str = "arm64", fetch_dir: Path | None = None,
            provided: set[str] | frozenset[str] = PROVIDED) -> tuple[dict[str, str], list[str]]:
    """Walk the dependency tree under Linux markers. Returns ``{name: version}`` and the
    names that were NOT installed here (pinned from the index instead)."""
    env = linux_env(arch)
    pins: dict[str, str] = {}
    from_index: list[str] = []
    todo = [Requirement(r) for r in roots]
    seen_extras: dict[str, set[str]] = {}
    while todo:
        req = todo.pop()
        name = canonicalize_name(req.name)
        extras = set(req.extras)
        if name in provided:
            continue
        if name in pins and extras <= seen_extras.get(name, set()):
            continue
        seen_extras.setdefault(name, set()).update(extras)
        try:
            dist = metadata.distribution(name)
            pins[name] = dist.version
            requires = dist.requires or []
        except metadata.PackageNotFoundError:
            # the name and range only: pip would judge the marker by THIS machine and skip it
            version, wheel = _newest_wheel(f"{req.name}{req.specifier}", arch, fetch_dir)
            pins[name] = version
            from_index.append(name)
            requires = _wheel_requires(wheel)
        for line in requires:
            sub = Requirement(line)
            if _applies(sub, env, seen_extras[name]):
                todo.append(sub)
    return dict(sorted(pins.items())), sorted(from_index)


def _pip(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-m", "pip", *args, "--disable-pip-version-check"],
                          capture_output=True, text=True)


def platform_args(arch: str) -> list[str]:
    out = ["--only-binary=:all:", "--implementation", "cp", "--python-version", PY]
    for p in PLATFORMS[arch]:
        out += ["--platform", p]
    return out


def _newest_wheel(spec: str, arch: str, fetch_dir: Path | None) -> tuple[str, Path]:
    dest = Path(fetch_dir or tempfile.mkdtemp(prefix="linux-deps-"))
    before = set(dest.glob("*.whl"))
    r = _pip("download", "--no-deps", "--quiet", *platform_args(arch), "-d", str(dest), spec)
    new = sorted(set(dest.glob("*.whl")) - before) or sorted(
        p for p in dest.glob("*.whl")
        if canonicalize_name(_WHEEL.match(p.name)["name"]) == canonicalize_name(Requirement(spec).name))
    if r.returncode != 0 or not new:
        raise SystemExit(f"no Linux {arch} wheel for {spec}:\n{r.stderr.strip()}")
    return _WHEEL.match(new[0].name)["ver"], new[0]


def check(pins: dict[str, str], arch: str, dest: Path) -> dict[str, str]:
    """Download every pin as a Linux wheel. Returns ``{name: wheel file or 'NO WHEEL: ...'}``."""
    dest.mkdir(parents=True, exist_ok=True)
    specs = [f"{n}=={v}" for n, v in pins.items()]
    r = _pip("download", "--no-deps", "--quiet", *platform_args(arch), "-d", str(dest), *specs)
    found = {canonicalize_name(_WHEEL.match(p.name)["name"]): p.name for p in dest.glob("*.whl")}
    out = {}
    for n, v in pins.items():
        if n in found:
            out[n] = found[n]
        elif r.returncode == 0:
            out[n] = "NO WHEEL: not downloaded"
        else:                                    # find each failure one by one
            one = _pip("download", "--no-deps", "--quiet", *platform_args(arch), "-d", str(dest),
                       f"{n}=={v}")
            out[n] = (next(p.name for p in dest.glob("*.whl")
                           if canonicalize_name(_WHEEL.match(p.name)["name"]) == n)
                      if one.returncode == 0 else "NO WHEEL: " + one.stderr.strip().splitlines()[-1])
    return out


def requirements_text(pins: dict[str, str], what: str, arch: str) -> str:
    head = (f"# Pinned by infra/linux_deps.py {what} --write (Linux {arch}, CPython {PY}).\n"
            "# The versions the tests passed with; every one has a binary wheel (checked).\n"
            "# Do not edit by hand: change pyproject.toml, install, and run the script again.\n")
    return head + "".join(f"{n}=={v}\n" for n, v in pins.items())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("what", choices=sorted(ROOTS))
    ap.add_argument("--arch", choices=sorted(PLATFORMS), default="arm64")
    ap.add_argument("--check", action="store_true", help="download every wheel (needs the internet)")
    ap.add_argument("--write", action="store_true",
                    help="write the pinned list (pipeline: forecasting/requirements-lambda.txt; "
                         "service: infra/service/requirements.txt)")
    ap.add_argument("--dest", default=None, help="where wheels go (default: a temp folder)")
    args = ap.parse_args(argv)
    dest = Path(args.dest or tempfile.mkdtemp(prefix=f"wheels-{args.what}-"))
    pins, from_index = closure(ROOTS[args.what], args.arch, dest, PROVIDED_BY[args.what])
    print(f"{args.what}: {len(pins)} packages for Linux {args.arch}, CPython {PY}")
    for n, v in pins.items():
        print(f"  {n}=={v}{'   (not installed here: newest in range)' if n in from_index else ''}")
    bad = []
    if args.check:
        result = check(pins, args.arch, dest)
        bad = [n for n, w in result.items() if w.startswith("NO WHEEL")]
        print("\nwheel check (risky ones first):")
        for n in [*(r for r in RISKY if r in result), *(n for n in result if n not in RISKY)]:
            print(f"  {'FAIL' if n in bad else 'ok  '} {n}: {result[n]}")
        print(f"\n{len(result) - len(bad)} of {len(result)} have a Linux {args.arch} wheel")
    if args.write:
        out = {"pipeline": ROOT / "forecasting" / "requirements-lambda.txt",
               "service": ROOT / "infra" / "service" / "requirements.txt"}.get(args.what)
        if out is None:
            raise SystemExit("--write is for the two images (pipeline, service) only")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(requirements_text(pins, args.what, args.arch), encoding="utf-8")
        print(f"wrote {out}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
