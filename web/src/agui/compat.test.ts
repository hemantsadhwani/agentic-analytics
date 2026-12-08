import { describe, expect, it } from "vitest";
import { compatState, compatTurnState } from "./compat";

describe("compatibility adapter (/api/ask -> blocks, never charts)", () => {
  it("answered: summary, table, sources, working; nothing invented", () => {
    const s = compatState({
      status: "answered",
      question: "q",
      text: "t",
      columns: ["a", "b"],
      rows: [["x", 1]],
      citations: [{ id: "d1", title: "Doc" }],
      check: { ok: true, numbers_checked: 1, unsupported: [] },
      route: "documents",
      sql: null,
    });
    expect(s.blocks.map((b) => b.type)).toEqual(["summary", "table", "sources", "working"]);
    expect(s.blocks.some((b) => ["bars", "line", "band", "tile"].includes(b.type))).toBe(false);
  });

  it("refused with a rephrase option: notice + 'You could ask instead:'", () => {
    const s = compatState({
      status: "refused",
      question: "What is the forecast for Mountain Bikes next quarter?",
      text: "Forecasts exist by product category and by sales territory region only.",
      options: [{ label: "Bikes (product category)", rephrase: "What is the forecast for Bikes next quarter?" }],
      route: "forecast",
    });
    expect(s.blocks).toEqual([
      { type: "notice", kind: "refused", text: "Forecasts exist by product category and by sales territory region only." },
      { type: "question", text: "You could ask instead:", choices: [{ label: "Bikes (product category)", question: "What is the forecast for Bikes next quarter?", metric: null }] },
    ]);
  });

  it("clarify with metric options: one question block", () => {
    const s = compatState({ status: "clarify", text: "Which margin?", options: [{ label: "Gross margin (%)", metric: "gross_margin_pct" }] });
    expect(s.blocks[0]).toEqual({ type: "question", text: "Which margin?", choices: [{ label: "Gross margin (%)", question: null, metric: "gross_margin_pct" }] });
  });

  it("signed-in turn: thread and read_as come through", () => {
    const r = compatTurnState({ thread: "th-9", read_as: "What were internet sales in France in 2013?", answer: { status: "answered", text: "t" } });
    expect(r.state.thread).toBe("th-9");
    expect(r.readAs).toBe("What were internet sales in France in 2013?");
  });
});
