"""The CLI: pause → resume approve/reject, --list, --no-gate, and crash → --resume."""

from __future__ import annotations

import shlex

import pytest

pytest.importorskip("langgraph")

from agentic_reporting.agents.report.run import REFUSED, main  # noqa: E402
from agentic_reporting.core import audit  # noqa: E402
from agentic_reporting.core.providers.fake import FactsFakeProvider  # noqa: E402
from agentic_reporting.core.store import open_store  # noqa: E402
from conftest import SALES_SPEC  # noqa: E402

APPROVE = ["--user", "carol", "--role", "approver"]


def _args(tmp_path, db, *extra):
    return ["--spec", str(SALES_SPEC), "--db", str(db), "--out", str(tmp_path / "out"),
            "--checkpoint-db", str(tmp_path / "cp.sqlite"), *extra]


def _cp(tmp_path):
    return ["--checkpoint-db", str(tmp_path / "cp.sqlite"), "--out", str(tmp_path / "out")]


def _audit(tmp_path):
    """The audit log of a CLI run: state.sqlite beside the checkpoint file."""
    return open_store(f"sqlite:///{tmp_path / 'state.sqlite'}")


def test_run_pauses_then_approve_publishes(tmp_path, sales_db, capsys, monkeypatch):
    monkeypatch.setenv("REPORT_APPROVER", "mallory")      # ignored: decided_by comes from --user
    assert main(_args(tmp_path, sales_db, "--thread", "t1", "--provider", "fake",
                      "--user", "dev1")) == 0
    out = capsys.readouterr().out
    assert "started by dev1" in out
    assert "PAUSED thread=t1 (publish?) started by dev1" in out
    assert "report: 4 sections, 37 numbers checked, 0 unverified" in out
    assert "budget: $0.0000/∞ · llm calls 4/∞ · stopped: paused" in out
    assert f"preview: {(tmp_path / 'out' / 'previews' / 't1.html').resolve()}" in out
    assert not (tmp_path / "out" / "reports").exists()          # nothing published yet

    assert main(["--resume", "--thread", "t1", "--decision", "approve", *APPROVE,
                 "--note", "looks right", *_cp(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "PUBLISHED " in out and "stopped: published" in out
    assert (tmp_path / "out" / "reports" / "sales_mbr" / "t1.md").is_file()
    assert (tmp_path / "out" / "reports" / "sales_mbr" / "t1.html").is_file()
    [row] = audit.recent(_audit(tmp_path))
    assert (row["decided_by"], row["started_by"], row["decision"], row["note"]) == \
        ("carol", "dev1", "approved", "looks right")

    assert main(["--list", *_cp(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "t1" in out and "approved" in out and "started by dev1" in out and "carol" in out


def test_the_printed_approve_command_works(tmp_path, sales_db, capsys, monkeypatch):
    """The hint line is a command a person copies: run it exactly as printed."""
    monkeypatch.chdir(tmp_path)          # the hint names the checkpoint relative to here
    assert main(["--spec", str(SALES_SPEC), "--db", str(sales_db), "--thread", "h1",
                 "--checkpoint-db", "cp.sqlite"]) == 0
    line = next(x for x in capsys.readouterr().out.splitlines() if "approve: python" in x)
    command = line.split("approve: ", 1)[1].split("   (or", 1)[0]
    argv = shlex.split(command)
    assert argv[:3] == ["python", "-m", "agentic_reporting.agents.report.run"]
    assert main(argv[3:]) == 0
    assert "PUBLISHED " in capsys.readouterr().out
    assert (tmp_path / "blobs" / "reports" / "sales_mbr" / "h1.md").is_file()


def test_without_the_approver_role_the_cli_refuses(tmp_path, sales_db, capsys):
    main(_args(tmp_path, sales_db, "--thread", "t4", "--provider", "fake"))
    capsys.readouterr()
    assert main(["--resume", "--thread", "t4", "--decision", "approve", "--user", "eve",
                 *_cp(tmp_path)]) == REFUSED
    err = capsys.readouterr().err
    assert "REFUSED thread=t4" in err and "'approver' role" in err
    assert not (tmp_path / "out" / "reports").exists()
    assert audit.recent(_audit(tmp_path)) == []
    # the refusal did not touch the thread: an approver can still decide it
    assert main(["--resume", "--thread", "t4", "--decision", "approve", *APPROVE,
                 *_cp(tmp_path)]) == 0


def test_four_eyes_on_the_cli(tmp_path, sales_db, capsys, monkeypatch):
    monkeypatch.setenv("REPORT_FOUR_EYES", "1")
    main(_args(tmp_path, sales_db, "--thread", "t5", "--provider", "fake", *APPROVE))
    assert "four-eyes rule is on: carol started this run" in capsys.readouterr().out
    assert main(["--resume", "--thread", "t5", "--decision", "approve", *APPROVE,
                 *_cp(tmp_path)]) == REFUSED
    assert "four-eyes rule" in capsys.readouterr().err
    assert main(["--resume", "--thread", "t5", "--decision", "approve", "--user", "dave",
                 "--role", "approver", *_cp(tmp_path)]) == 0


def test_bad_user_or_thread_is_a_usage_error(tmp_path, sales_db, capsys):
    assert main(_args(tmp_path, sales_db, "--provider", "fake", "--user", "a:b")) == 2
    assert "bad --user/--role" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        main(_args(tmp_path, sales_db, "--thread", "no spaces", "--provider", "fake"))


def test_reject_prints_rejected(tmp_path, sales_db, capsys):
    main(_args(tmp_path, sales_db, "--thread", "t2", "--provider", "fake"))
    assert main(["--resume", "--thread", "t2", "--decision", "reject", *APPROVE,
                 *_cp(tmp_path)]) == 0
    assert "REJECTED thread=t2" in capsys.readouterr().out
    assert not (tmp_path / "out" / "reports").exists()
    assert audit.recent(_audit(tmp_path))[0]["decision"] == "rejected"


def test_no_gate_auto_publishes(tmp_path, sales_db, capsys):
    assert main(_args(tmp_path, sales_db, "--no-gate", "--provider", "fake")) == 0
    out = capsys.readouterr().out
    assert "PUBLISHED " in out and "PAUSED" not in out
    [row] = audit.recent(_audit(tmp_path))
    assert (row["decision"], row["decided_by"]) == ("auto (--no-gate)", "none (--no-gate)")


def test_default_provider_is_fake_with_a_note(tmp_path, sales_db, capsys, caplog):
    with caplog.at_level("WARNING", logger="agentic_reporting.core.providers.router"):
        assert main(_args(tmp_path, sales_db, "--no-gate")) == 0
    assert "using the offline 'fake' provider" in caplog.text
    assert "provider=fake" in capsys.readouterr().out


def test_without_out_everything_sits_beside_the_checkpoint(tmp_path, sales_db, capsys):
    """One folder holds the whole local state: checkpoints, audit, reports, previews."""
    cp = ["--checkpoint-db", str(tmp_path / "state" / "cp.sqlite")]
    assert main(["--spec", str(SALES_SPEC), "--db", str(sales_db), "--thread", "d1", *cp]) == 0
    assert main(["--resume", "--thread", "d1", "--decision", "approve", *APPROVE, *cp]) == 0
    folder = tmp_path / "state"
    assert (folder / "blobs" / "previews" / "d1.html").is_file()
    assert (folder / "blobs" / "reports" / "sales_mbr" / "d1.md").is_file()
    assert audit.find(open_store(f"sqlite:///{folder / 'state.sqlite'}"), "d1")["decision"] == "approved"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["state"]


class CrashOnSecondSection(FactsFakeProvider):
    """Raises on the second model call, once, like a process dying mid-run."""

    def __init__(self) -> None:
        super().__init__()
        self.attempts = 0
        self.crashed = False

    def complete(self, **kw):
        self.attempts += 1
        if self.attempts == 2 and not self.crashed:
            self.crashed = True
            raise RuntimeError("simulated crash on section 2")
        return super().complete(**kw)


def test_crash_then_resume_completes_without_redrafting(tmp_path, sales_db, capsys):
    provider = CrashOnSecondSection()
    rc = main(_args(tmp_path, sales_db, "--thread", "tc", "--no-gate"), provider=provider)
    err = capsys.readouterr().err
    assert rc == 1 and "CRASHED thread=tc" in err and "--resume --thread tc" in err
    assert len(provider.calls) == 1                     # section 1 drafted and checkpointed

    rc = main(["--resume", "--thread", "tc", *_cp(tmp_path)], provider=provider)
    out = capsys.readouterr().out
    assert rc == 0 and "continuing thread tc" in out and "PUBLISHED " in out
    assert len(provider.calls) == 4                     # section 1 was NOT re-drafted
    assert audit.recent(_audit(tmp_path))[0]["thread"] == "tc"


def test_resume_guards(tmp_path, sales_db, capsys):
    assert main(["--resume", "--thread", "nope", *_cp(tmp_path)]) == 2
    main(_args(tmp_path, sales_db, "--thread", "t3", "--provider", "fake"))
    assert main(["--resume", "--thread", "t3", *_cp(tmp_path)]) == 2      # paused: needs decision
    assert "paused at the gate" in capsys.readouterr().err
