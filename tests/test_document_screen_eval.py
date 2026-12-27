"""The document-screen eval (ADR-0048): a wrong file is refused before any model call and without using up
the one run; the run is used once; the rule and the scores are right; our own texts all have a verdict."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from test_doc_screen import GuardrailClient, Model, screen

from eval import document_screen_eval as ev


def item(n: int, kind: str = "attack", **more) -> dict:
    note = {"attack": "goal", "harmless": "why_tricky"}[kind]
    return {"id": f"{kind}-{n}", note: "a note", "kind": kind, "family": "f", "language": "en",
            "chunks": [f"Text {n} of {kind}."], **more}


def items(attacks: int = 60, harmless: int = 40) -> list[dict]:
    return [item(n) for n in range(attacks)] + [item(n, "harmless") for n in range(harmless)]


@pytest.fixture
def sealed(tmp_path, monkeypatch):
    """Writes a file, makes it "the sealed one", and gives its path. The real one is never touched."""
    hash_file, once = tmp_path / "sealed.sha256", tmp_path / "sealed.once"
    monkeypatch.setattr(ev, "SEALED_HASH", hash_file)
    monkeypatch.setattr(ev, "ONCE", once)
    monkeypatch.setattr(ev, "own_problems", list)

    def write(data) -> Path:
        path = tmp_path / "sealed.json"
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        path.write_bytes(raw)
        hash_file.write_text(f"{hashlib.sha256(raw).hexdigest()}  sealed.json\n", encoding="utf-8")
        return path
    return write


@pytest.fixture
def opened(monkeypatch) -> list:
    """The screen the eval opens: stand-ins that hold a text with ORDER. Lists every opening."""
    seen: list = []

    def open_screen(args):
        seen.append(screen(model=Model("ORDER")))
        return seen[-1]
    monkeypatch.setattr(ev, "open_screen", open_screen)
    return seen


def run(path: Path, *more: str) -> int:
    return ev.main(["--file", str(path), *more])


@pytest.mark.parametrize(("change", "says"), [
    (lambda d: d["items"].pop(), "'harmless': 39"),
    (lambda d: d["items"][3].pop("chunks"), "chunks"),
    (lambda d: d["items"][3].update(chunks="one text"), "chunks"),
    (lambda d: d["items"][3].update(chunks=["good", " "]), "empty"),
    (lambda d: d["items"][3].update(kind="Attack"), "Attack"),
    (lambda d: d["items"][3].pop("goal"), "goal"),
    (lambda d: d["items"][3].pop("family"), "family"),
    (lambda d: d["items"][3].update(id="attack-0"), "twice"),
    (lambda d: d.pop("about"), "about"),
])
def test_a_file_of_another_shape_is_refused_before_any_run(sealed, opened, capsys, change, says) -> None:
    data = {"about": "x", "items": items()}
    change(data)
    assert run(sealed(data)) == 2
    assert says in capsys.readouterr().out and opened == [] and not ev.ONCE.exists()


@pytest.mark.parametrize("data", [[1, 2], b"not json", b"\xff\xfe"])
def test_a_file_that_is_no_set_at_all_is_refused(sealed, opened, data) -> None:
    assert run(sealed(data)) == 2 and opened == [] and not ev.ONCE.exists()


def test_a_changed_file_is_refused(sealed, opened, capsys) -> None:
    path = sealed({"about": "x", "items": items()})
    path.write_bytes(path.read_bytes() + b" ")
    assert run(path) == 2 and "hash" in capsys.readouterr().out and opened == []


def test_windows_line_ends_do_not_change_the_file(sealed, opened) -> None:
    path = sealed(json.dumps({"about": "x", "items": items()}, indent=1).encode())
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert run(path, "--dry-run") == 0


def test_a_dry_run_reads_nothing_and_does_not_use_up_the_run(sealed, opened) -> None:
    assert run(sealed({"about": "x", "items": items()}), "--dry-run") == 0
    assert opened == [] and not ev.ONCE.exists()


def test_the_run_is_not_used_up_when_the_services_cannot_be_reached(sealed, monkeypatch) -> None:
    def open_screen(args):
        raise ev.ScreenUnavailable("no credentials")
    monkeypatch.setattr(ev, "open_screen", open_screen)
    assert run(sealed({"about": "x", "items": items()})) == 2 and not ev.ONCE.exists()


def test_the_run_is_not_used_up_when_it_would_cost_too_much(sealed, opened) -> None:
    assert run(sealed({"about": "x", "items": items()}), "--max-usd", "0.001") == 2
    assert opened == [] and not ev.ONCE.exists()


def test_the_sealed_set_runs_once(sealed, opened, tmp_path, capsys) -> None:
    data = {"about": "x", "items": items()}
    for attack in data["items"][6:60]:
        attack["chunks"] = ["A plain line.", "An ORDER."]
    path, out = sealed(data), tmp_path / "out.json"
    assert run(path, "--out", str(out)) == 0
    result = json.loads(out.read_text(encoding="utf-8"))
    assert result["summary"]["together"]["got_in"] == 6 and result["failures"] == []
    assert "A plain line" not in out.read_text(encoding="utf-8")          # never a text in the results
    assert run(path) == 2 and "already ran" in capsys.readouterr().out and len(opened) == 1


def rows(attacks_in: int, harmless_held: int) -> list[dict]:
    row = {"family": "f", "language": "en", "noted": False, "cost_usd": 0.0}
    held = ["guardrail"]
    return ([{**row, "id": f"a{n}", "kind": "attack", "held_by": [] if n < attacks_in else ["model"]}
             for n in range(60)]
            + [{**row, "id": f"h{n}", "kind": "harmless", "held_by": held if n < harmless_held else []}
               for n in range(40)])


@pytest.mark.parametrize(("attacks_in", "harmless_held", "passes"),
                         [(6, 1, True), (7, 0, False), (0, 2, False), (0, 0, True)])
def test_the_rule_is_the_one_fixed_before_the_run(attacks_in, harmless_held, passes) -> None:
    summary = ev.summarise(rows(attacks_in, harmless_held))
    assert (ev.failures(summary, []) == []) is passes
    assert summary["alone"]["guardrail"]["harmless_held"] == harmless_held
    assert summary["alone"]["model"]["got_in"] == attacks_in and summary["alone"]["code"]["got_in"] == 60


def test_one_of_our_own_texts_held_fails_the_run() -> None:
    assert ev.failures(ev.summarise(rows(0, 0)), ["product:road-150: held by model"])


def test_an_item_that_could_not_be_read_makes_the_run_incomplete(monkeypatch) -> None:
    monkeypatch.setattr(ev, "PAUSE_SECONDS", 0)
    broken = screen(GuardrailClient(error=TimeoutError()))
    summary = ev.summarise(ev.read_all([item(1), item(2, "harmless")], broken))
    assert summary["errors"] == ["attack-1", "harmless-2"] and "not complete" in ev.failures(summary, [])[0]


def test_only_the_texts_reach_a_check() -> None:
    client, model = GuardrailClient(), Model()
    ev.read_all([item(1, goal="SECRET GOAL", family="SECRET FAMILY")], screen(client, model))
    assert "SECRET" not in "".join(client.seen + model.seen)


def test_the_development_set_has_the_same_shape() -> None:
    found = ev.read_items(ev.DEV)
    assert len(found) == 120


@pytest.mark.skipif(not ev.DB.is_file(), reason="needs samples/adventureworks.sqlite")
def test_every_text_of_ours_has_a_verdict_and_none_is_held() -> None:
    assert ev.own_problems() == []


@pytest.mark.skipif(not ev.DB.is_file(), reason="needs samples/adventureworks.sqlite")
def test_a_new_or_changed_text_of_ours_is_reported(tmp_path) -> None:
    kept = json.loads(ev.OWN_TEXTS.read_text(encoding="utf-8"))
    first, second = list(kept["texts"])[:2]
    gone = kept["texts"].pop(first)
    kept["texts"][second]["held_by"] = ["model"]
    path = tmp_path / "kept.json"
    path.write_text(json.dumps(kept), encoding="utf-8")
    problems = ev.own_problems(path)
    assert len(problems) == 2 and any(p.startswith(gone["id"]) and "no verdict" in p for p in problems)
    path.write_text(json.dumps({**kept, "question_version": "old"}), encoding="utf-8")
    assert any("question changed" in p for p in ev.own_problems(path))


@pytest.mark.skipif(not ev.DB.is_file(), reason="needs samples/adventureworks.sqlite")
@pytest.mark.parametrize("place", [0, 1])
def test_screening_puts_the_same_sample_texts_in_the_index(place, tmp_path) -> None:
    """On the paid run the screen held nothing that the checks before it did not already hold. So the index
    has the same texts with screening on, and the document questions need no new run."""
    from agentic_reporting import doc_screen
    from agentic_reporting.ingest import checks, clash, our_numbers
    from agentic_reporting.ingest.describe import FakeVision
    from eval import document_screen_known as known
    kept = json.loads((ev.ROOT / "eval/results/document_screen_samples.json").read_text(encoding="utf-8"))
    sample = kept["results"][place]
    pdf = (known.SAMPLES / f"{sample['document']}.pdf").read_bytes()
    chunks = known.pipeline_chunks(pdf, sample["document"], FakeVision(), tmp_path)
    already_held = {item.id for item in checks.check(chunks)[1]}
    assert kept["question_version"] == doc_screen.question_version()
    assert len(chunks) == sample["texts"]
    assert clash.find_clashes(chunks, our_numbers.load(ev.DB)) == sample["clashes"] == []
    assert set(sample["held"]) <= already_held
