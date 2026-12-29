"""The sales pipeline as it is deployed, offline: the Lambda handler on moto's S3, the image,
the owner's bootstrap lines, and the state machine beside the code. No call leaves the computer."""

from __future__ import annotations

import json
import re
import sys
import zipfile
from pathlib import Path

import pytest
import sales_helpers as company
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from agentic_reporting.data.warehouse_write import Readers
from sales_pipeline import raw, steps
from sales_pipeline.handler import handler
from sales_pipeline.publish import read_pointer
from sales_pipeline.storage import BucketStore
from sales_pipeline.warehouse_load import Warehouse

ROOT = Path(__file__).resolve().parents[2]
SALES_TF = (ROOT / "infra" / "modules" / "app" / "sales.tf").read_text(encoding="utf-8")
sys.path.insert(0, str(ROOT / "infra"))

import linux_deps  # noqa: E402
import package_pipeline_source  # noqa: E402

BUCKET = "aref-dev-sales-test"


@pytest.fixture
def aws(monkeypatch):
    """The pipeline on moto's S3, with fake credentials."""
    moto = pytest.importorskip("moto")
    import boto3
    for var in ("AWS_PROFILE", "AWS_SESSION_TOKEN"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=BUCKET)
        store = BucketStore(BUCKET, client=s3)
        for table, lines in company.company().items():
            company.send(store, table, lines)
        yield steps.Settings(store, company.open_contract())


def drive(settings: steps.Settings, number: int) -> dict:
    """What the state machine does: one handler call for each step, the state passed as JSON."""
    state = {"run_id": f"run-{number}", "started_at": f"2026-12-28T0{number}:00:00Z"}
    step: str | None = "land"
    while step:
        event = json.loads(json.dumps({"step": step, "state": state}))
        state = handler(event, settings=settings)
        step = steps.NEXT[step].get(state["status"])
    return state


def live_equals(store, version: str) -> bool:
    """``live/`` holds exactly the files of this version."""
    copies = [key for key in store.keys("live/") if key]
    return len(copies) == 29 and all(
        store.get(key) == store.get(key.replace("live/gold/", f"gold/{version}/")
                                       .replace("live/silver/", f"silver/{version}/")) for key in copies)


def test_the_handler_publishes_and_the_folder_athena_reads_follows(aws):
    end = drive(aws, 1)
    assert end["status"] == "refreshed" and end["tables_changed"] == 29
    assert live_equals(aws.store, end["version"])
    assert drive(aws, 2)["tables_changed"] == 0          # nothing new, nothing written


def test_a_run_that_died_before_the_refresh_is_repaired_by_the_next(aws):
    version = drive(aws, 1)["version"]
    aws.store.put("live/gold/dim_store/data.parquet", b"half a copy")
    assert drive(aws, 2)["tables_changed"] == 1 and live_equals(aws.store, version)


def test_a_person_can_withdraw_a_file_and_roll_back(aws):
    first = drive(aws, 1)["version"]
    company.send(aws.store, "FactInternetSales", [company.sale(9000, day=30)], folder="b")
    second = drive(aws, 2)["version"]
    back = handler({"step": "roll_back", "version": first}, settings=aws)
    assert back["status"] == "refreshed" and first != second and live_equals(aws.store, first)
    file_id = raw.raw_files(aws.store)[-1].id
    handler({"step": "decide", "target": file_id, "decision": "withdrawn"}, settings=aws)
    assert drive(aws, 3)["version"] == first == read_pointer(aws.store).live.version


def test_a_returned_table_counts_as_new_on_s3_even_at_the_same_key(aws):
    aws.store.client.put_bucket_versioning(Bucket=BUCKET, VersioningConfiguration={"Status": "Enabled"})
    first = company.company()["DimProduct"]
    company.send(aws.store, "DimProduct", first)            # written again: the bucket keeps versions now
    drive(aws, 1)
    for number, price in ((2, "150.0000"), (3, "100.0000"), (4, "150.0000")):
        company.send(aws.store, "DimProduct", [company.product(1, "Red Helmet", price=price), first[1]])
        assert drive(aws, number)["landed"] == 1
        assert str(company.rows(aws.store, "gold", "dim_product")[0]["list_price"]) == price


def test_the_handler_keeps_a_decision_and_refuses_a_name_nobody_has(aws):
    drive(aws, 1)
    target = raw.raw_files(aws.store)[-1].id
    kept = handler({"step": "decide", "target": target, "decision": "accepted", "reason": "ok"}, settings=aws)
    assert (kept["decision"], kept["reason"]) == ("accepted", "ok")
    with pytest.raises(raw.UnknownTarget):
        handler({"step": "decide", "target": "v-typo", "decision": "accepted"}, settings=aws)


def test_the_function_may_write_every_place_the_code_writes_and_only_add_where_nothing_changes(aws):
    """The folders of a real run beside the two write grants in sales.tf."""
    first = drive(aws, 1)["version"]
    company.send(aws.store, "FactInternetSales", [company.sale(9000, day=30)], folder="b")
    aws.store.put("incoming/stranger/x.csv", b"1")
    drive(aws, 2)
    handler({"step": "roll_back", "version": first}, settings=aws)
    grants = {sid: set(re.findall(r'"([a-z_/]+)"', body)) for sid, body in re.findall(
        r'Sid\s+= "(AddToRawNeverReplace|WriteVersionsAndRecords)".*?for p in \[(.*?)\]', SALES_TF, re.S)}
    assert grants["AddToRawNeverReplace"] == {"raw", "ops/raw_files", "ops/refused_files", "ops/arrivals",
                                              "ops/versions"}
    written = {"/".join(k.split("/")[:2]) if k.startswith("ops/") else k.split("/")[0]
               for k in aws.store.keys("") if not k.startswith("incoming/")}
    assert written == grants["AddToRawNeverReplace"] | grants["WriteVersionsAndRecords"]


def test_a_broken_step_is_written_down(aws):
    state = {"run_id": "run-9", "started_at": "2026-12-28T09:00:00Z"}
    handler({"step": "fail", "state": state, "error": "MemoryError", "cause": "too big"}, settings=aws)
    record = json.loads(aws.store.get("ops/run_balance/run-9.json"))
    assert record["status"] == "failed" and "MemoryError" in record["message"]


def test_s3_refuses_a_second_raw_copy_and_a_late_switch(aws):
    store = aws.store
    assert store.write_new("raw/x", b"1") and not store.write_new("raw/x", b"2")
    assert store.get("raw/x") == b"1"
    assert store.swap("gold/live.json", b"1", "") and not store.swap("gold/live.json", b"2", "")
    _, tag = store.read_tagged("gold/live.json")
    assert store.swap("gold/live.json", b"3", tag) and not store.swap("gold/live.json", b"4", tag)


class OwnerLine:
    """The owner's connection to the warehouse. It keeps each statement; the reader role exists already."""

    def __init__(self):
        self.said, self.closed = [], False

    def execute(self, sql, _values=()):
        self.said.append(sql)
        return self

    def fetchone(self):
        return (1,)

    def close(self):
        self.closed = True


def test_a_deploy_lets_new_readers_in_and_touches_nothing_else(aws, monkeypatch):
    """The deploy sends this step. No version is live yet, and no table, file or pointer is asked for."""
    line = OwnerLine()
    monkeypatch.setattr("sales_pipeline.warehouse_load.connect", lambda url, read_only: line)
    readers = Readers("aref_reader", ("arn:aws:iam::1:role/chat", "arn:aws:iam::1:role/tower"))
    settings = steps.Settings(aws.store, aws.contract, Warehouse("dsql://admin@x", readers))
    before = sorted(aws.store.keys(""))
    for _ in range(2):                          # each deploy sends it again
        line.said.clear()
        assert handler({"step": "grant"}, settings=settings)["status"] == "granted"
        assert line.said[1:] == ["AWS IAM GRANT aref_reader TO 'arn:aws:iam::1:role/chat'",
                                 "AWS IAM GRANT aref_reader TO 'arn:aws:iam::1:role/tower'"]
        assert "pg_roles" in line.said[0]
    assert line.closed and sorted(aws.store.keys("")) == before


def test_a_grant_without_a_warehouse_is_an_error(aws):
    with pytest.raises(ValueError, match="no warehouse"):
        handler({"step": "grant"}, settings=aws)


def test_an_unknown_step_is_an_error(aws):
    with pytest.raises(ValueError, match="unknown step"):
        handler({"step": "drop_everything"}, settings=aws)


# --- Terraform and the code agree ----------------------------------------------------------------

def _pairs(text: str) -> dict[str, str]:
    return dict(re.findall(r'(\w+)\s*=\s*"(\w+)"', text))


def test_the_state_machine_has_the_order_the_code_has():
    after = _pairs(re.search(r"sales_steps\s+= \{(.*?)\}", SALES_TF).group(1))
    block = re.search(r"sales_choices = \{\n(.*?)\n  \}", SALES_TF, re.S).group(1)
    choices = {name: _pairs(body) for name, body in re.findall(r"^    (\w+)\s+= \{ (.*?) \}$", block, re.M)}
    assert len(choices) == 5
    assert {step.lower() for step in after} == set(steps.STEPS)
    for step, ways in steps.NEXT.items():
        following = after[step.capitalize()]
        if following in choices:
            on_aws = {status: next_.lower() for status, next_ in choices[following].items()
                      if next_ not in ("Waiting", "Done")}
            assert on_aws == ways, step
            ends = {status for status, next_ in choices[following].items() if next_ in ("Waiting", "Done")}
            assert all(steps.ENDS[status] for status in ends), step
        else:       # one way on: whatever the status, and the code knows only one
            assert set(ways.values()) in ({following.lower()}, set()), step


def test_the_image_holds_the_pipeline_and_the_source_columns_but_no_data(tmp_path):
    package_pipeline_source.build(tmp_path / "s.zip", "abc1234")
    names = zipfile.ZipFile(tmp_path / "s.zip").namelist()
    assert {"sales_pipeline/handler.py", "specs/sales_tables.yaml", "samples/__init__.py",
            "samples/load_adventureworks.py"} <= set(names)
    assert [n for n in names if n.startswith("samples/")] == ["samples/__init__.py",
                                                              "samples/load_adventureworks.py"]
    docker = (ROOT / "forecasting" / "Dockerfile.lambda").read_text(encoding="utf-8")
    assert "COPY sales_pipeline ${LAMBDA_TASK_ROOT}/sales_pipeline" in docker
    assert re.search(r"^pyarrow==", (ROOT / "forecasting" / "requirements-lambda.txt").read_text(), re.M)


@pytest.mark.parametrize(("what", "path"), [("pipeline", "forecasting/requirements-lambda.txt"),
                                            ("service", "infra/service/requirements.txt")])
def test_the_pinned_list_of_an_image_has_every_package_it_asks_for(what, path):
    """The image installs the pinned file and nothing else. A name added only to ``ROOTS`` never gets in."""
    pinned = {canonicalize_name(line.split("==")[0]) for line in (ROOT / path).read_text().splitlines()
              if "==" in line}
    asked = {canonicalize_name(Requirement(root).name) for root in linux_deps.ROOTS[what]}
    assert asked - pinned - linux_deps.PROVIDED_BY[what] == set()
    assert "psycopg-binary" in pinned           # the driver's compiled half: an extra, not a name of its own


def test_the_deploy_packs_the_warehouse_packages_its_tests_ran_with():
    deploy = (ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    installs = [line for line in deploy.splitlines() if "pip install -e" in line and "forecast" in line]
    assert installs and all("warehouse" in line for line in installs)


def test_every_package_folder_is_listed_so_an_installed_copy_is_complete():
    import tomllib
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    listed = set(project["tool"]["setuptools"]["packages"])
    for top in {name.split(".")[0] for name in listed}:
        for start in (ROOT / top).rglob("__init__.py"):
            name = ".".join(start.parent.relative_to(ROOT).parts)
            assert name in listed, f"{name} is missing from packages in pyproject.toml"


def test_every_image_that_installs_the_project_copies_every_package():
    import tomllib
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    folders = {name.split(".")[0] for name in project["tool"]["setuptools"]["packages"]}
    installs = re.compile(r"pip install[^\n]*[\s\"'](-e )?\.(\[|[\s\"']|$)", re.M)
    skipped = {"node_modules", ".terraform"}
    found = [path for path in ROOT.rglob("Dockerfile*") if not skipped & set(path.parts)
             and installs.search(path.read_text(encoding="utf-8"))]
    assert ROOT / "Dockerfile" in found
    for path in found:
        before_install = path.read_text(encoding="utf-8").split("pip install")[0]
        copied = set(re.findall(r"^COPY (\w+) ", before_install, re.M))
        assert folders <= copied, f"{path.name} does not copy {sorted(folders - copied)}"


def test_on_in_dev_and_off_everywhere_else():
    for path, value in (("modules/app/sales.tf", "false"), ("envs/dev/variables.tf", "true"),
                        ("envs/prod/variables.tf", "false")):
        text = (ROOT / "infra" / path).read_text(encoding="utf-8")
        block = re.search(r'variable "sales_pipeline_enabled" \{(.*?)\n\}', text, re.S).group(1)
        assert re.search(rf"default\s+= {value}", block), path


def test_dev_reads_the_warehouse_and_prod_has_none_yet():
    for env, value in (("dev", "read"), ("prod", "off")):
        text = (ROOT / "infra" / "envs" / env / "variables.tf").read_text(encoding="utf-8")
        block = re.search(r'variable "sales_warehouse" \{(.*?)\n\}', text, re.S).group(1)
        assert f'"{value}"' in block.split("default")[-1], env


def test_the_owners_bootstrap_lines_name_only_this_products_tables():
    values = {"account_id": "111122223333", "region": "ap-south-1"}
    text = (ROOT / "infra" / "bootstrap" / "sales_policy.json.tftpl").read_text(encoding="utf-8")
    policy = json.loads(re.sub(r"\$\{(\w+)\}", lambda m: values[m.group(1)], text))
    for statement in policy["Statement"]:
        assert not [a for a in statement["Action"] if "*" in a or a.startswith("athena:StartQuery")]
        for resource in statement["Resource"]:
            assert resource.endswith(":catalog") or re.search(
                r":(database|table)/aref_(dev|prod)_sales_\*|:workgroup/aref-(dev|prod)-sales$", resource)
    oidc = (ROOT / "infra" / "bootstrap" / "oidc.tf").read_text(encoding="utf-8")
    assert "policy_arn = aws_iam_policy.deploy_sales.arn" in oidc
