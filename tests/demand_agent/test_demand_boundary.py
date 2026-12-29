"""The two agents' boundaries (ADR-0036), checked by reading the code and by importing it.

* the sales assistant (``agentic_reporting``) never imports the demand agent: it talks to it
  over HTTP only;
* the demand agent takes from ``agentic_reporting`` only six platform modules: token
  verification, identity parsing, the model gateway, the tracing set-up, the JSON line writer and
  the prompt loader
  (``demand_agent/__init__.py``);
* the Lambda front door loads light: no pandas, no forecasting code, no boto3, no provider;
* neither Lambda handler imports the laptop-only modules, and those refuse to run in Lambda.
"""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
ALLOWED = ("agentic_reporting.core.tokens", "agentic_reporting.core.identity",
           "agentic_reporting.core.providers",
           "agentic_reporting.core.tracing", "agentic_reporting.core.jsonlines",
           "agentic_reporting.core.prompts")
LOCAL_ONLY = ("demand_agent.devkeys", "eval.demand_sample", "demand_agent.conformance",
              "demand_agent.__main__")
HANDLERS = ("demand_agent.lambda_front", "demand_agent.worker")


def imports_of(path: Path) -> set[str]:
    """Every module a file imports, by name (``from a import b`` gives ``a`` and ``a.b``)."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            out.add(node.module)
            out |= {f"{node.module}.{a.name}" for a in node.names}
        elif isinstance(node, ast.Call) and getattr(node.func, "attr", getattr(
                node.func, "id", "")) in ("import_module", "__import__") and node.args and \
                isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            out.add(node.args[0].value)
    return out


def files(package: str) -> list[Path]:
    found = sorted((ROOT / package).rglob("*.py"))
    assert found, package
    return found


def under(name: str, roots: tuple[str, ...] | str) -> bool:
    roots = (roots,) if isinstance(roots, str) else roots
    return any(name == r or name.startswith(f"{r}.") for r in roots)


def loaded_after(code: str, env: dict[str, str] | None = None) -> list[str]:
    """``sys.modules`` after ``code`` runs in a fresh interpreter."""
    out = subprocess.run([sys.executable, "-c", f"{code}\nimport sys, json\n"
                          "print(json.dumps(sorted(sys.modules)))"],
                         cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
                         timeout=180, env={**os.environ, **(env or {})})
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout.strip().splitlines()[-1])


# --- (a) the sales assistant never imports the demand agent --------------------------------------

def test_the_sales_assistant_never_imports_the_demand_agent() -> None:
    bad = {f"{p.relative_to(ROOT)}: {m}" for p in files("agentic_reporting")
           for m in imports_of(p) if under(m, "demand_agent")}
    assert not bad
    for p in files("agentic_reporting"):
        text = p.read_text(encoding="utf-8")
        assert "import demand_agent" not in text and "from demand_agent" not in text, p


def test_importing_the_sales_assistants_demand_review_loads_no_demand_agent() -> None:
    pytest.importorskip("httpx")
    mods = loaded_after("import agentic_reporting.core.demand_review")
    assert not [m for m in mods if under(m, "demand_agent")]


# --- (b) the demand agent's six platform modules ----------------------------------------------

def test_the_demand_agent_imports_only_six_platform_modules_from_the_sales_assistant() -> None:
    used = {m for p in files("demand_agent") for m in imports_of(p) if under(m, "agentic_reporting")}
    assert used, "the agent verifies tokens with agentic_reporting.core.tokens"
    assert all(under(m, ALLOWED) for m in used), sorted(m for m in used if not under(m, ALLOWED))


# --- (c) the front door loads light ------------------------------------------------------------

HEAVY = ("pandas", "numpy", "statsforecast", "sklearn", "boto3", "botocore", "mlflow",
         "agentic_reporting.core.providers", "anthropic", "openai", "forecasting")


def test_the_lambda_front_door_loads_no_heavy_or_model_code() -> None:
    pytest.importorskip("a2a")
    mods = loaded_after("import demand_agent.lambda_front")
    assert "demand_agent.lambda_front" in mods and "a2a" in mods
    heavy = sorted(m for m in mods if under(m, HEAVY))
    assert not heavy, heavy


def test_the_worker_does_load_the_forecasting_code_it_needs() -> None:
    """The check above is not vacuous: the worker, a separate function, loads it all."""
    pytest.importorskip("a2a")
    pytest.importorskip("pandas")
    mods = loaded_after("import demand_agent.worker")
    assert "pandas" in mods and "forecasting.backtest" in mods


# --- (d) the handlers never import laptop-only code ----------------------------------------------

@pytest.mark.parametrize("handler", HANDLERS)
def test_a_lambda_handler_does_not_import_laptop_only_modules(handler: str) -> None:
    path = ROOT / Path(*handler.split(".")).with_suffix(".py")
    direct = {m for m in imports_of(path) if under(m, LOCAL_ONLY)}
    assert not direct
    pytest.importorskip("a2a")
    if handler.endswith("worker"):
        pytest.importorskip("pandas")
    mods = loaded_after(f"import {handler}")
    assert not [m for m in mods if under(m, LOCAL_ONLY)]


def test_the_handlers_run_in_lambda_and_the_laptop_modules_do_not() -> None:
    pytest.importorskip("a2a")
    mods = loaded_after("import demand_agent.lambda_front",
                        env={"AWS_LAMBDA_FUNCTION_NAME": "aref-dev-demand-front"})
    assert "demand_agent.lambda_front" in mods


# --- (e) laptop-only code refuses to run in Lambda ---------------------------------------------

REFUSE = {
    "devkeys": "import demand_agent.devkeys",
    "DevKeys": "import os\nos.environ.pop('AWS_LAMBDA_FUNCTION_NAME')\n"
               "import demand_agent.devkeys as d\n"
               "os.environ['AWS_LAMBDA_FUNCTION_NAME'] = 'f'\nd.DevKeys()",
    "conformance": "import demand_agent.conformance",
    "sample": "from pathlib import Path\nfrom eval.demand_sample import sample\n"
              "sample(Path('samples/adventureworks.sqlite'))",
    "local mode": "from demand_agent.__main__ import main\n"
                  "main(['--db', 'x', '--store', 'y'])",
}


@pytest.mark.parametrize("what", list(REFUSE))
def test_laptop_only_code_raises_inside_lambda(what: str) -> None:
    pytest.importorskip("a2a")
    out = subprocess.run([sys.executable, "-c", REFUSE[what]], cwd=ROOT, capture_output=True,
                         text=True, encoding="utf-8", timeout=180,
                         env={**os.environ, "AWS_LAMBDA_FUNCTION_NAME": "aref-dev-demand-front"})
    assert out.returncode != 0
    assert "RuntimeError" in out.stderr and "refuses to run in AWS Lambda" in out.stderr, \
        out.stderr[-1500:]
