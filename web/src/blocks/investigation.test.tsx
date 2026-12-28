import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { findings, investigationAnswer, investigationEvents, partialAnswer, plan, Q_DEC, working } from "@/fixtures/investigation";
import { replay, mockFetch } from "@/agui/mock";
import { makeRunInput, runAgui, type RunSnapshot } from "@/agui/run";
import { compatState } from "@/agui/compat";
import { AnswerView } from "./AnswerView";
import { BlockList, BlockView } from "./BlockList";
import { isAnswerState, type AnswerState, type Block, type Finding } from "./model";
import { findingMark } from "./components/FindingBlock";
import { UnknownBlock } from "./components/UnknownBlock";

describe("investigation blocks", () => {
  it("the final answer: summary first, the data note above the plan and the findings, the work last", () => {
    const { container } = render(<BlockList blocks={investigationAnswer.blocks} />);
    const order = [...container.querySelectorAll(":scope > div > [data-block]")].map((n) => n.getAttribute("data-block"));
    expect(order).toEqual(["summary", "data_notes", "plan", "finding", "finding", "finding", "finding", "finding", "working"]);
    expect(screen.getByText(/^Data gap: December 2013 has no reseller data: reseller data ends on 29 November 2013/)).toBeInTheDocument();
    expect(screen.getByText("Every number in this answer was checked against the data.")).toBeInTheDocument();
    const note = screen.getByRole("note", { name: "Data note" });
    expect(within(note).getByText(/^December 2013 has no reseller data: reseller data ends on 29 November 2013/)).toBeInTheDocument();
    expect(within(note).getByText("Written by code from the data's own dates")).toBeInTheDocument();
  });

  it("the plan: one lane per task with its status in words, follow-ups marked, who made the plan, the totals", () => {
    render(<BlockView block={plan({ t1: "done", t2: "running", t3: "running", t4: "running", t5: "queued" }, { model_calls: 12, cost_usd: 0.00848, ms: 11350 })} />);
    const section = screen.getByRole("region", { name: "The plan" });
    expect(within(section).getByTestId("plan-by")).toHaveTextContent("Plan by the planner");
    const lanes = within(section).getAllByRole("listitem").filter((li) => li.hasAttribute("data-task"));
    expect(lanes.map((l) => l.getAttribute("aria-label"))).toEqual([
      "Sales analyst: Done",
      "Sales analyst: Running",
      "Forecast check: Running",
      "Documents: Running",
      "Sales analyst: Waiting",
    ]);
    expect(within(lanes[0]!).getByText("by channel")).toBeInTheDocument();
    expect(within(lanes[0]!).getByText("91 ms")).toBeInTheDocument();
    expect(within(lanes[4]!).getByText("Follow-up")).toBeInTheDocument();
    expect(within(section).getByText("running at the same time")).toBeInTheDocument();
    expect(within(section).getByText("12 model calls · $0.00848 · 11,350 ms")).toBeInTheDocument();
    expect(within(section).getByText("Agents at work")).toBeInTheDocument();
  });

  it("a standard plan says so", () => {
    render(<BlockView block={plan({ t1: "done" }, { plan_by: "standard", status: "partial" })} />);
    expect(screen.getByTestId("plan-by")).toHaveTextContent("Standard plan (the planner's plan did not pass the checks)");
    expect(screen.getByText("Partly done")).toBeInTheDocument();
  });

  it("code first: says who planned, and why the planner was or was not asked", () => {
    const note = "Planner not needed: France holds 102% of the rise (by sales territory country).";
    const { rerender } = render(<BlockView block={plan({ t1: "done" }, { plan_by: "standard", plan_note: note })} />);
    expect(screen.getByTestId("plan-by")).toHaveTextContent(/^Plan by code$/);
    expect(screen.getByTestId("plan-note")).toHaveTextContent(note);
    rerender(<BlockView block={plan({ t1: "done" }, { plan_by: "planner", plan_note: "Planner called: no part of any split stands out." })} />);
    expect(screen.getByTestId("plan-by")).toHaveTextContent("Plan by code, then the planner");
  });

  it("a finding: its title, the code's lines, the check mark, the rows behind Show table, its sources", async () => {
    const user = userEvent.setup();
    render(<BlockList blocks={[findings.channel!, findings.documents!]} />);
    const channel = screen.getByRole("article", { name: "Total sales by channel" });
    expect(within(channel).getByText("Reseller: 3,416,235 to 0, change -3,416,235, 102.8% of the fall")).toBeInTheDocument();
    expect(within(channel).getByText("Checked by code against its rows")).toBeInTheDocument();
    await user.click(within(channel).getByRole("button", { name: "Show table" }));
    expect(within(channel).getByRole("table")).toHaveTextContent("3,416,234.85");
    const docs = screen.getByRole("article", { name: "Promotions and data notes" });
    expect(within(docs).getByText(/AdventureWorks data notes, Reseller data ends on 29 November 2013/)).toBeInTheDocument();
  });

  it("a finding that failed or could not be checked says so quietly", () => {
    const failed = partialAnswer.blocks.find((b): b is Finding => b.type === "finding" && b.status === "failed")!;
    expect(findingMark(failed)).toEqual({ tone: "plain", text: "No finding: did not finish within 15 s." });
    const unchecked: Finding = { ...findings.channel!, status: "unchecked", checked: false };
    expect(findingMark(unchecked)?.text).toBe("Could not be checked against its rows, so its numbers are not used in the answer.");
    expect(findingMark({ ...findings.channel!, status: "nothing", checked: null })?.text).toBe("Nothing found for this question.");
    expect(findingMark(findings.forecast!)).toBeNull(); // nothing to check: no mark, no claim
    render(<BlockList blocks={partialAnswer.blocks} />);
    expect(screen.getByText("No finding: did not finish within 15 s.")).toBeInTheDocument();
    expect(screen.getByText("Limit reached")).toBeInTheDocument();
    expect(screen.getByText(/Not finished, so not in the answer: Documents \(t4\)/)).toBeInTheDocument();
    expect(screen.getByText("Code wrote this answer from the rows; the model's wording did not pass the check.")).toBeInTheDocument();
  });

  it("a working snapshot draws the plan and the findings so far, and no summary", () => {
    const s = working(plan({ t1: "done", t2: "running", t3: "running" }), [findings.channel!]);
    render(<AnswerView run={{ steps: [], agents: [], state: s, status: "running", error: null, mode: "agui" }} question={Q_DEC} />);
    expect(screen.getByText("Working", { selector: "span" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "The plan" })).toBeInTheDocument();
    expect(screen.getByRole("article", { name: "Total sales by channel" })).toBeInTheDocument();
    expect(screen.queryByText(/^Data gap/)).toBeNull();
  });

  it("the page never computes a number: every number shown is one the blocks carry", async () => {
    const user = userEvent.setup();
    for (const state of [investigationAnswer, partialAnswer]) {
      const { container, unmount } = render(<BlockList blocks={state.blocks} />);
      for (const b of screen.queryAllByRole("button", { name: /show table|show the work/i })) await user.click(b);
      const carried = new Set<string>();
      const walk = (v: unknown) => {
        if (typeof v === "number") carried.add(String(Math.abs(v)));
        else if (typeof v === "string") for (const m of v.matchAll(/\d[\d,]*(?:\.\d+)?/g)) carried.add(m[0].replace(/,/g, ""));
        else if (Array.isArray(v)) v.forEach(walk);
        else if (v && typeof v === "object") Object.values(v).forEach(walk);
      };
      walk(state);
      const shown: string[] = [];
      const w = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
      for (let n = w.nextNode(); n; n = w.nextNode()) for (const m of (n.nodeValue ?? "").matchAll(/\d[\d,]*(?:\.\d+)?/g)) shown.push(m[0].replace(/,/g, ""));
      expect(shown.filter((n) => !carried.has(n))).toEqual([]);
      unmount();
    }
  });
});

describe("live steps: grouped under their agent", () => {
  it("parallel agents share a row, each with its own steps and status; the run's own steps stay in order", async () => {
    const f = mockFetch({ "/api/agui": () => replay(investigationEvents()) });
    const seen: RunSnapshot[] = [];
    await runAgui(
      { endpoint: "/api/agui", fallback: "/api/ask", input: makeRunInput(Q_DEC), fallbackBody: {}, adapt: (b) => ({ state: compatState(b) }), fetchImpl: f },
      (s) => seen.push(s),
    );
    // the moment four agents ran at once
    const mid = seen.find((s) => s.agents.filter((a) => a.status === "running").length === 4)!;
    render(<AnswerView run={mid} question={Q_DEC} />);
    expect(screen.getByText("Working: a plan, several agents at the same time, then the checker…")).toBeInTheDocument();
    expect(screen.getByText("At the same time:")).toBeInTheDocument();
    const groups = [...document.querySelectorAll("[data-agent]")].map((g) => g.textContent);
    expect(groups).toEqual(["Sales analyst(running)", "Sales analyst(running)", "Forecast check(running)", "Documents(running)"]);
    const steps = screen.getByRole("list", { name: "Steps" });
    expect(within(steps).getAllByText("(done)").length).toBe(3); // understand, measure, plan
  });
});

describe("an old cached page (before this release) still draws the answer", () => {
  // The old page's dispatcher knew these types; anything else went to UnknownBlock. Its
  // isAnswerState is unchanged by this release (model.ts).
  const OLD = new Set(["summary", "kpis", "tile", "bars", "line", "band", "share", "names", "table", "sources", "working", "question", "notice"]);
  const OldBlockList = ({ blocks }: { blocks: Block[] }) => (
    <div>
      {blocks.map((b, i) => (
        <div key={i}>{OLD.has(b.type) ? <BlockView block={b} /> : <UnknownBlock type={b.type} />}</div>
      ))}
    </div>
  );

  it("an old page only gets the final snapshot: it passes isAnswerState and shows the summary first", async () => {
    const user = userEvent.setup();
    const state: AnswerState = JSON.parse(JSON.stringify(investigationAnswer));
    expect(isAnswerState(state)).toBe(true);
    render(<OldBlockList blocks={state.blocks} />);
    expect(screen.getByText(/^Data gap: December 2013 has no reseller data: reseller data ends on 29 November 2013/)).toBeInTheDocument();
    // the new blocks are skipped quietly, one line each, never a crash
    expect(screen.getAllByText(/needs a newer version of this page/)).toHaveLength(7); // data notes, plan, 5 findings
    // the data notes still reach an old page through the working's assumptions
    await user.click(screen.getByRole("button", { name: /show the work/i }));
    expect(screen.getByText(/combined numbers stop at 2013-11-29/)).toBeInTheDocument();
    // and a partial answer's unfinished part is a plain limit notice it already knows
    render(<OldBlockList blocks={partialAnswer.blocks} />);
    expect(screen.getByText(/Not finished, so not in the answer/)).toBeInTheDocument();
  });
});
