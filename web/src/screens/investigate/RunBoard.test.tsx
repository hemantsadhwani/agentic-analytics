import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { RunSnapshot, Step, SubAgent } from "@/agui/run";
import type { InvestigateCaps } from "@/api/views";
import type { AnswerState } from "@/blocks/model";
import { findings, investigationAnswer, partialAnswer, plan, working } from "@/fixtures/investigation";
import { RunBoard } from "./RunBoard";
import type { Finding } from "@/blocks/model";
import { findingMark } from "@/blocks/components/FindingBlock";
import { boardModel, checkerText, parallelSentence, taskOf, type Card } from "./board";

const CAPS: InvestigateCaps = { tasksPerRound: 6, rounds: 2, modelCalls: 14, usd: 0.02, hardStopSeconds: 75 };
type Run = Pick<RunSnapshot, "steps" | "agents" | "state" | "status" | "error" | "startedAt" | "endedAt">;
const IDLE: Run = { steps: [], agents: [], state: null, status: "idle", error: null, startedAt: null, endedAt: null };

let n = 1;
const step = (name: string, status: Step["status"] = "done", agent: string | null = null, t0?: number, t1?: number): Step => ({ id: n++, name, status, agent, t0, t1 });
const LABEL = { sales: "Sales analyst", forecast: "Forecast check", documents: "Documents", relationships: "Relationships" } as const;
const sub = (task: string, name: keyof typeof LABEL, status: SubAgent["status"], t0?: number, t1?: number): SubAgent => ({
  id: `r-1:${task}`,
  name,
  label: LABEL[name],
  status,
  at: 3,
  t0,
  t1,
});
const GATE_PLAN = [step("understand"), step("measure"), step("plan")];

function draw(run: Partial<Run>, caps: InvestigateCaps | null = CAPS) {
  return render(<RunBoard run={{ ...IDLE, ...run }} caps={caps} />);
}
const node = (name: string) => document.querySelector<HTMLElement>(`[data-node="${name}"]`)!;
const column = (agent: string) => document.querySelector<HTMLElement>(`[data-agent-column="${agent}"]`)!;
const meter = (label: string) => document.querySelector<HTMLElement>(`[data-meter="${label}"]`)!;

describe("the run board", () => {
  it("idle: the design, nothing lit, the timeline and meters waiting", () => {
    draw({});
    const board = screen.getByRole("region", { name: "The run board" });
    expect(board).toHaveAttribute("data-phase", "idle");
    for (const name of ["Gate", "Measure", "Planner", "Checker", "Writer", "Run record"]) {
      expect(node(name)).toHaveAttribute("data-state", "idle");
      expect(within(node(name)).getByText("(not started)")).toBeInTheDocument();
    }
    expect(within(node("Gate")).getByText("Is this a 'why did it change' question on one known metric?")).toBeInTheDocument();
    const agents = screen.getByRole("list", { name: "The four specialist agents" });
    expect(within(agents).getAllByRole("listitem").map((li) => li.getAttribute("data-agent-column"))).toEqual(["sales", "forecast", "documents", "relationships"]);
    expect(within(column("forecast")).getByText("tools only, no model")).toBeInTheDocument();
    expect(within(column("forecast")).getByText("MCP")).toBeInTheDocument();
    expect(screen.getByText("The timeline of a run appears here.")).toBeInTheDocument();
    expect(within(meter("Model calls")).getByText("– of 14")).toBeInTheDocument();
    expect(within(meter("Cost")).getByText("– of $0.02")).toBeInTheDocument();
    expect(within(meter("Time")).getByText("– of 75 s")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Round 1" })).toBeNull();
  });

  it("the plan arrived with three tasks queued: the planner says so, each card is queued", () => {
    draw({ status: "running", startedAt: 0, steps: GATE_PLAN, state: working(plan({ t1: "queued", t2: "queued", t3: "queued" }), []) });
    expect(node("Gate")).toHaveAttribute("data-state", "done");
    expect(node("Measure")).toHaveAttribute("data-state", "done");
    expect(within(node("Planner")).getByText("3 tasks · planner")).toBeInTheDocument();
    const round = screen.getByRole("region", { name: "Round 1" });
    const cards = round.querySelectorAll("[data-task-card]");
    expect([...cards].map((c) => c.getAttribute("data-state"))).toEqual(["queued", "queued", "queued"]);
    expect(within(round).getAllByText("Queued")).toHaveLength(3);
    // still running: an agent with no task is not "not needed" yet
    expect(column("relationships")).toHaveAttribute("data-state", "idle");
    expect(screen.queryByText("Not needed for this question")).toBeNull();
    expect(within(meter("Model calls")).getByText("2 of 14")).toBeInTheDocument();
  });

  it("two agents working at once: two columns active, two moving connectors, the live step line", () => {
    const { container } = draw({
      status: "running",
      startedAt: 0,
      steps: [...GATE_PLAN, step("pick_cuts", "running", "r-1:t2", 10), step("call_tool", "running", "r-1:t3", 11)],
      agents: [sub("t1", "sales", "done", 10, 12), sub("t2", "sales", "running", 10), sub("t3", "forecast", "running", 11), sub("t4", "documents", "done", 10, 20)],
      state: working(plan({ t1: "done", t2: "running", t3: "running", t4: "done" }), [findings.channel!, findings.documents!]),
    });
    expect(column("sales")).toHaveAttribute("data-state", "active");
    expect(column("forecast")).toHaveAttribute("data-state", "active");
    expect(column("documents")).toHaveAttribute("data-state", "done");
    expect(container.querySelectorAll("[data-agent-column] .board-flow")).toHaveLength(2);
    const t2 = container.querySelector("[data-task-card='t2']") as HTMLElement;
    expect(within(t2).getByText("Working")).toBeInTheDocument();
    expect(within(t2).getByText("Choosing how to split the change")).toBeInTheDocument();
    // the standard splits, done first by code, marked as the playbook rule's
    const t1 = container.querySelector("[data-task-card='t1']") as HTMLElement;
    expect(t1).toHaveAttribute("data-state", "done");
    expect(within(t1).getByText("Added by the playbook rule")).toBeInTheDocument();
    expect(node("Checker")).toHaveAttribute("data-state", "active");
    expect(within(node("Checker")).getByText("2 findings checked against their rows")).toBeInTheDocument();
    expect(screen.getByText("Agents at work.")).toBeInTheDocument(); // the polite live line, once per stage
  });

  it("round 2 appears with a task the playbook rule added", () => {
    const p = plan({ t1: "done", t2: "done", t3: "done", t4: "done", t5: "running" });
    draw({ status: "running", startedAt: 0, steps: [...GATE_PLAN, step("follow_up")], agents: [sub("t5", "sales", "running", 30)], state: working(p, []) });
    const r2 = screen.getByRole("region", { name: "Round 2 · after reading the findings" });
    expect(within(r2).getByText("Where did the Reseller sales change sit by promotion type?")).toBeInTheDocument();
    expect(within(r2).getByText("Added by the playbook rule")).toBeInTheDocument();
    expect(within(node("Planner")).getByText("4 tasks · planner · 1 follow-up")).toBeInTheDocument();
  });

  it("finished: every node done, an unused agent is not needed, a done card shows its checked finding", () => {
    const { container } = draw({
      status: "done",
      startedAt: 0,
      endedAt: 8000,
      steps: [...GATE_PLAN, step("follow_up"), step("write_answer"), step("check")],
      agents: [sub("t1", "sales", "done", 1000, 1100), sub("t2", "sales", "done", 1000, 2600), sub("t3", "forecast", "done", 1000, 1100), sub("t4", "documents", "done", 1000, 3200), sub("t5", "sales", "done", 3400, 4400)],
      state: investigationAnswer,
    });
    for (const name of ["Gate", "Measure", "Planner", "Checker", "Writer", "Run record"]) expect(node(name)).toHaveAttribute("data-state", "done");
    expect(column("relationships")).toHaveAttribute("data-state", "unused");
    expect(container.querySelector("[data-unused='relationships']")).toHaveTextContent("Not needed for this question");
    const t1 = container.querySelector("[data-task-card='t1']") as HTMLElement;
    expect(within(t1).getByRole("button")).toHaveTextContent("Total sales by channel");
    expect(within(t1).getByText("Checked by code")).toBeInTheDocument();
    expect(within(t1).getByText("0.1 s")).toBeInTheDocument(); // 91 ms: SQL only, no model
    expect(within(t1).getByText("Added by the playbook rule")).toBeInTheDocument();
    expect(within(node("Checker")).getByText("4 findings checked against their rows · 1 with nothing to check")).toBeInTheDocument();
    expect(within(node("Writer")).getByText("Summary written; its numbers passed the check")).toBeInTheDocument();
    expect(screen.queryByText(/Stopped at a limit/)).toBeNull();
    expect(container.querySelectorAll("[data-bar]")).toHaveLength(5);
  });

  it("partial at a cap: the meter that hit warns, and the board says what that means", () => {
    const at: AnswerState = {
      ...partialAnswer,
      blocks: partialAnswer.blocks.map((b) => (b.type === "plan" ? { ...b, model_calls: 14 } : b)),
    };
    draw({ status: "done", startedAt: 0, endedAt: 16000, steps: [...GATE_PLAN, step("write_answer"), step("check")], state: at });
    expect(screen.getByRole("note")).toHaveTextContent("Stopped at a limit. The answer names what did not finish.");
    expect(within(meter("Model calls")).getByText("Limit reached")).toBeInTheDocument();
    expect(within(meter("Cost")).queryByText("Limit reached")).toBeNull();
    expect(within(node("Run record")).getByText("Run closed: partly done")).toBeInTheDocument();
    expect(within(node("Writer")).getByText("The model's summary did not pass; code wrote it from the rows")).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Model calls" })).toHaveAttribute("aria-valuetext", "14 of 14");
  });

  it("a clarify at the gate: the gate says where it went, nothing below lights up", () => {
    const clarify: AnswerState = { version: 1, status: "clarify", question: "Why did margin fall in 2013?", thread: null, blocks: [{ type: "question", text: "Margin in dollars or as a percent?", choices: [] }] };
    draw({ status: "done", startedAt: 0, endedAt: 500, steps: [step("understand")], state: clarify });
    expect(node("Gate")).toHaveAttribute("data-state", "stopped");
    expect(within(node("Gate")).getByText("It asked a question back")).toBeInTheDocument();
    for (const name of ["Measure", "Planner", "Checker", "Writer", "Run record"]) expect(node(name)).toHaveAttribute("data-state", "idle");
    for (const a of ["sales", "forecast", "documents", "relationships"]) expect(column(a)).toHaveAttribute("data-state", "idle");
    expect(screen.getByText("The timeline of a run appears here.")).toBeInTheDocument();
    expect(within(meter("Model calls")).getByText("– of 14")).toBeInTheDocument();
  });

  it("an ordinary question typed here: answered by the ordinary chat route", () => {
    const m = boardModel({ ...IDLE, status: "done", steps: [step("understand"), step("write_sql"), step("run_sql")], state: { version: 1, status: "answered", question: "Sales by month, 2013", thread: null, blocks: [] } }, CAPS);
    expect(m.gate).toEqual({ state: "stopped", text: "Answered by the ordinary chat route" });
    expect(m.investigated).toBe(false);
    const live = boardModel({ ...IDLE, status: "running", steps: [step("understand"), step("write_sql", "running")] }, CAPS);
    expect(live.gate.text).toBe("Not a 'why' question: the ordinary chat route answers");
  });

  it("health without caps: plain counts, no bars", () => {
    draw({ status: "done", startedAt: 0, endedAt: 8000, steps: GATE_PLAN, state: investigationAnswer }, null);
    expect(within(meter("Model calls")).getByText("12")).toBeInTheDocument();
    expect(within(meter("Cost")).getByText("$0.00848")).toBeInTheDocument();
    expect(within(meter("Time")).getByText("11.3 s")).toBeInTheDocument();
    expect(screen.queryByRole("meter")).toBeNull();
  });

  it("'X s of agent work in Y s on the clock' only when Y is smaller than X", () => {
    const card = (id: string, ms: number, t0: number, t1: number): Card => ({
      id, agent: "sales", round: 1, ask: "", state: "done", step: null, ms, playbook: false, note: "", finding: null, t0, t1,
    });
    expect(parallelSentence([card("t1", 2000, 0, 2000), card("t2", 1500, 100, 1600), card("t3", 1000, 200, 1200)])).toBe("3 tasks: 4.5 s of agent work in 2.0 s on the clock.");
    // one after the other: no claim of parallel work
    expect(parallelSentence([card("t1", 1000, 0, 1000), card("t2", 1000, 1000, 2000)])).toBeNull();
    expect(parallelSentence([card("t1", 1000, 0, 1000)])).toBeNull();
    // events that reached the page in one burst: the page's clock cannot speak for the run
    expect(parallelSentence([card("t1", 2000, 0, 5), card("t2", 1500, 1, 6)])).toBeNull();
    draw({
      status: "done",
      startedAt: 0,
      endedAt: 9000,
      steps: GATE_PLAN,
      agents: [sub("t1", "sales", "done", 1000, 1100), sub("t2", "sales", "done", 1000, 2600), sub("t3", "forecast", "done", 1000, 1100), sub("t4", "documents", "done", 1000, 3200), sub("t5", "sales", "done", 3400, 4400)],
      state: investigationAnswer,
    });
    // service: 91 + 1536 + 109 + 2238 + 1016 ms = 5.0 s of work; this page saw 1.0 s to 4.4 s = 3.4 s
    expect(screen.getByTestId("parallel")).toHaveTextContent("5 tasks: 5.0 s of agent work in 3.4 s on the clock.");
  });

  it("the checker counts only findings a check applies to, and says the rest plainly", () => {
    const names: Finding = { type: "finding", task_id: "t6", agent: "relationships", agent_label: "Relationships", title: "What belongs to Bikes", status: "ok", lines: ["Mountain Bikes, Road Bikes"], checked: null };
    const ok = findings.channel!;
    expect(checkerText([ok, ok, ok, ok, ok, names])).toBe("5 findings checked against their rows · 1 lists names only");
    expect(checkerText([ok])).toBe("1 finding checked against its rows");
    const bad: Finding = { ...ok, checked: false, status: "unchecked" };
    expect(checkerText([ok, ok, ok, ok, bad])).toBe("4 checked · 1 could not be checked");
    expect(checkerText([ok, bad, names, names])).toBe("1 checked · 1 could not be checked · 2 list names only");
    // the forecast that could not be compared: nothing to check, not a failure
    expect(checkerText([ok, findings.forecast!])).toBe("1 finding checked against its rows · 1 with nothing to check");
    // the card and the answer say the same of a names-only finding
    expect(findingMark(names)).toEqual({ tone: "plain", text: "Names only: no numbers to check." });
    const p = plan({ t1: "done" });
    p.tasks = [...p.tasks!, { id: "t6", agent: "relationships", label: "Relationships", ask: "What belongs to Bikes?", round: 2, status: "done", ms: 900, steps: [], note: "" }];
    const { container } = draw({ status: "running", startedAt: 0, steps: GATE_PLAN, agents: [sub("t6", "relationships", "done", 10, 20)], state: working(p, [ok, names]) });
    expect(within(container.querySelector("[data-task-card='t6']") as HTMLElement).getByText("Names only: no numbers to check")).toBeInTheDocument();
    expect(within(node("Checker")).getByText("1 finding checked against its rows · 1 lists names only")).toBeInTheDocument();
  });

  it("the timeline's light bands: the writer's steps make one band, and a legend names them in order", () => {
    const m = boardModel(
      { ...IDLE, status: "done", startedAt: 0, endedAt: 9000, steps: [step("understand", "done", null, 1, 2), step("plan", "done", null, 100, 900), step("follow_up", "done", null, 3000, 3200), step("write_answer", "done", null, 4000, 5000), step("check", "done", null, 5000, 5100), step("write_answer", "done", null, 5100, 6000), step("check", "done", null, 6000, 6050)], state: investigationAnswer },
      CAPS,
    );
    expect(m.bands.map((b) => [b.name, b.t0, b.t1])).toEqual([
      ["Planning", 100, 900],
      ["Planning round 2", 3000, 3200],
      ["Writing and checking", 4000, 6050],
    ]);
    draw({
      status: "done",
      startedAt: 0,
      endedAt: 9000,
      steps: [step("plan", "done", null, 100, 900), step("follow_up", "done", null, 3000, 3200), step("write_answer", "done", null, 4000, 5000), step("check", "done", null, 5000, 5100)],
      agents: [sub("t1", "sales", "done", 1000, 2200)],
      state: investigationAnswer,
    });
    expect(screen.getByTestId("band-legend")).toHaveTextContent("Light bands, in order: planning · planning round 2 · writing and checking");
    for (const b of document.querySelectorAll("[data-band]")) expect(b).toHaveAttribute("title", b.getAttribute("data-band"));
  });

  it("a sub-agent id names its task, retries included", () => {
    expect(taskOf("r-1:t3")).toBe("t3");
    expect(taskOf("6f1c-aa:t3:2")).toBe("t3");
    expect(taskOf("nothing")).toBeNull();
  });
});
