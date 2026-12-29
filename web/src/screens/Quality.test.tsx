import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Quality } from "@/api/tower";
import { quality } from "@/fixtures/tower";
import { openScreen } from "@/test/app";

const open = (changes: Partial<Quality> = {}) => openScreen("/quality", { "/api/quality": { ...quality, ...changes } });
afterEach(() => vi.unstubAllGlobals());

describe("Quality", () => {
  it("shows each score against its pass mark, and says in words when it is below", async () => {
    open({ scores: [...quality.scores, { agent: "report", release: "release-9f8e7d6", score: 0.895, pass_mark: 0.9, measured_at: "2026-12-22T09:30:00Z" }] });
    const table = await screen.findByRole("table", { name: "Scores by agent and release" });
    const lines = within(table).getAllByRole("row").slice(1);
    expect(lines[0]).toHaveTextContent("Actionrelease-abc123493%90%Passed29 Dec 2026");
    expect(lines[3]).toHaveTextContent("Reportrelease-9f8e7d689.5%90%Below the mark22 Dec 2026");
  });

  it("counts feedback by week, in the words of the signals", async () => {
    open();
    const feedback = await screen.findByRole("region", { name: "Feedback by week" });
    expect(feedback).toHaveTextContent("Week of 28 Dec 2026Approved: 3Approved with changes: 1Thumb down: 2Week of 21 Dec 2026Thumb up: 6");
  });

  it("shows of each change what was found, the failing test, the fix and the way to its pull request", async () => {
    open();
    const note = quality.notes[0]!;
    const changes = await screen.findByRole("region", { name: "What feedback changed" });
    expect(changes).toHaveTextContent(`Found${note.found}Failing test${note.failing_test}Fix${note.fix}In ${note.file}`);
    expect(within(changes).getByRole("link", { name: `Find its pull request, for: ${note.found} (new tab)` })).toHaveAttribute("href", note.pull_request);
  });

  it("shows a finding that has no test, fix or pull request yet", async () => {
    const found = "The ticket is too long.";
    open({ notes: [{ ...quality.notes[0]!, found, file: null, failing_test: null, fix: null, pull_request: null }] });
    const changes = await screen.findByRole("region", { name: "What feedback changed" });
    expect(changes).toHaveTextContent(`Found${found}No pull request yet.`);
    expect(within(changes).queryByRole("link")).not.toBeInTheDocument();
  });

  it("names the agents that the proof says nothing about", async () => {
    open();
    expect(await screen.findByText("No fault is planted in these agents, so the proof says nothing about them: Action, Improvement.")).toBeInTheDocument();
  });

  it("shows the pass marks of the planted faults before the proof has run", async () => {
    open();
    const marks = await screen.findByRole("list", { name: "Pass marks" });
    expect(within(marks).getAllByText("Not run yet")).toHaveLength(3);
    expect(marks).toHaveTextContent("Pass mark: at least 14 of 20");
  });

  it("says of a proof that ran which marks it reached and which it missed", async () => {
    open({ planted_faults: { planted: 20, found: 15, fixed: 9, bad_fixes_let_through: 1, ran_at: "2026-12-30T09:00:00Z" } });
    expect(await screen.findByText("20 faults were planted. The proof ran on 30 Dec 2026.")).toBeInTheDocument();
    const [found, fixed, bad] = within(screen.getByRole("list", { name: "Pass marks" })).getAllByRole("listitem");
    expect(found).toHaveTextContent("Faults found15Pass mark: at least 14 of 20Mark reached");
    expect(fixed).toHaveTextContent("Faults fixed9Pass mark: at least 10 of 20Mark missed");
    expect(bad).toHaveTextContent("Mark reached");
  });

  it("says in each part when there is nothing yet", async () => {
    open({ scores: [], feedback: [], notes: [] });
    for (const words of ["Not run yet: no release has gone through these tests.", "Nobody has given feedback yet.", "No change is proposed yet."]) {
      expect(await screen.findByText(words)).toBeInTheDocument();
    }
  });
});
