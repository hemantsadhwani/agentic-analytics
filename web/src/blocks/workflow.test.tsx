import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { Step } from "@/agui/run";
import { byCategory } from "@/fixtures/answers";
import { AnswerView, StepList } from "./AnswerView";
import type { Block, Trace, TraceSpan } from "./model";
import { stepDoers } from "./workflow";

const SLM = "chat Amazon Nova Micro (fine-tuned)";
const GEMMA = "chat google.gemma-3-12b-it";

const steps = (...names: string[]): Step[] => names.map((name, id) => ({ id, name, status: "done" }));

/** A trace as dev sent it on 22 Dec 2026: [depth, kind, name] per span, under the agent's own. */
function trace(modelCalls: number, ...spans: [number, TraceSpan["kind"], string][]): Trace {
  const all: [number, TraceSpan["kind"], string][] = [[0, "agent", "invoke_agent sales-assistant"], ...spans];
  return {
    type: "trace",
    trace_id: "4bf92f3577b34da6a3ce929d0e0e4736",
    total_ms: 1400,
    model_calls: modelCalls,
    cost_usd: 0.00002,
    spans: all.map(([depth, kind, name]) => ({ depth, kind, name, start_ms: 0, ms: 1 })),
  } as Trace;
}

const tags = (s: Step[], t?: Trace) => s.map((x) => stepDoers(s, t).get(x.id) ?? null);

// "How much did the online store bring in during 2012?": the SLM reads, code writes the SQL
const storeSteps = steps("guardrail", "understand", "read", "check_reading", "resolve_dates", "write_sql", "run_sql", "write_answer");
const storeTrace = trace(1, [1, "step", "guardrail"], [1, "step", "understand"], [1, "step", "read"], [2, "model", SLM],
  [1, "guardrail", "check_reading"], [1, "step", "resolve_dates"], [1, "step", "write_sql"],
  [1, "tool", "execute_tool governed_sql"], [1, "step", "write_answer"]);

describe("who did each step", () => {
  it("the same step is a model's or code's, as this answer's own trace says", () => {
    expect(tags(storeSteps, storeTrace)).toEqual(["Guardrail", "Code", "Fine-tuned SLM", "Code", "Code", "Code", "Code", "Code"]);
    const trend = steps("guardrail", "understand", "resolve_dates", "write_sql", "run_sql", "write_answer");
    const t = trace(2, [1, "step", "guardrail"], [1, "step", "understand"], [1, "step", "resolve_dates"], [1, "step", "write_sql"],
      [2, "model", GEMMA], [2, "model", GEMMA], [1, "tool", "execute_tool governed_sql"], [1, "step", "write_answer"]);
    expect(tags(trend, t)).toEqual(["Guardrail", "Code", "Code", "Gemma 3 12B", "Code", "Code"]);
  });

  it("a document answer: a search tool, a model that writes, and the guardrail on both sides", () => {
    const s = steps("guardrail", "understand", "read", "retrieve", "write_answer", "check", "guardrail");
    const t = trace(2, [1, "step", "guardrail"], [1, "step", "understand"], [1, "step", "read"], [2, "model", SLM],
      [1, "tool", "execute_tool document_search"], [1, "step", "write_answer"], [2, "model", GEMMA], [1, "guardrail", "check"], [1, "step", "guardrail"]);
    expect(tags(s, t)).toEqual(["Guardrail", "Code", "Fine-tuned SLM", "Search tool", "Gemma 3 12B", "Code", "Guardrail"]);
  });

  it("no trace yet, or one that does not line up: only the steps that always have the same doer", () => {
    const quiet = ["Guardrail", null, "Fine-tuned SLM", "Code", "Code", null, "Code", null];
    expect(tags(storeSteps)).toEqual(quiet);
    const short = { ...storeTrace, spans: storeTrace.spans!.slice(0, -1) }; // spans left out
    expect(tags(storeSteps, short)).toEqual(quiet);
    const swapped = { ...storeTrace, spans: storeTrace.spans!.map((s) => (s.name === "write_sql" ? { ...s, name: "write_cypher" } : s)) };
    expect(tags(storeSteps, swapped)).toEqual(quiet);
  });

  it("an investigation gets no tags: half of them would hide its model calls", () => {
    const s = steps("guardrail", "measure", "plan", "run_cut", "check").map((x) => (x.name === "run_cut" ? { ...x, agent: "t1" } : x));
    expect(stepDoers(s, storeTrace).size).toBe(0);
  });

  it("a model this page does not know keeps its own id", () => {
    expect(tags(steps("pick_tool"), trace(1, [1, "step", "pick_tool"], [2, "model", "chat some.new-model"]))).toEqual(["some.new-model"]);
  });
});

describe("the Agent workflow panel", () => {
  const draw = (blocks: Block[], s = storeSteps) =>
    render(<AnswerView run={{ steps: s, state: { ...byCategory, blocks }, status: "done", error: null, mode: "agui" }} question="" />);

  it("is collapsed, says its steps and model calls, and opens into tagged steps", async () => {
    const user = userEvent.setup();
    draw([...byCategory.blocks, storeTrace as Block]);
    const trigger = screen.getByRole("button", { name: "Agent workflow · 8 steps · 1 model call" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    await user.click(trigger);
    const items = within(screen.getByRole("list", { name: "Steps" })).getAllByRole("listitem").map((li) => li.textContent);
    expect(items[0]).toBe("Screening the text with Bedrock GuardrailsGuardrail(done)");
    expect(items[2]).toBe("Reading the question with our fine-tuned small modelFine-tuned SLM(done)");
    expect(screen.queryByText("Steps it ran")).not.toBeInTheDocument();
  });

  it("sits above Show the work and Trace; with neither, it comes last", () => {
    const order = () => [...document.querySelectorAll("[data-block]")].map((e) => e.getAttribute("data-block")).slice(-3);
    const { unmount } = draw([...byCategory.blocks, storeTrace as Block]);
    expect(order()).toEqual(["workflow", "working", "trace"]);
    unmount();
    draw([{ type: "summary", text: "One line.", checked: null }]);
    expect(order()).toEqual(["summary", "workflow"]);
  });

  it("an answer with no steps has no panel", () => {
    draw(byCategory.blocks, []);
    expect(screen.queryByRole("button", { name: /^Agent workflow/ })).not.toBeInTheDocument();
  });

  it("the live list names each step in words and tags the ones already certain", () => {
    render(<StepList steps={storeSteps.slice(0, 3)} running />);
    expect(screen.getByText("Screening the text with Bedrock Guardrails")).toBeInTheDocument();
    expect(screen.getByText("Fine-tuned SLM")).toBeInTheDocument();
    expect(screen.queryByText("guardrail")).not.toBeInTheDocument();
  });
});
