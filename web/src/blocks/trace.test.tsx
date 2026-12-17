import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { investigationTrace, sqlTrace } from "@/fixtures/trace";
import { investigationAnswer } from "@/fixtures/investigation";
import { AnswerView } from "./AnswerView";
import { BlockList } from "./BlockList";
import { barGeometry, formatDuration, TraceBlock, traceSummary } from "./components/TraceBlock";
import type { Block } from "./model";

describe("the trace panel", () => {
  it("is collapsed by default, with a one-line summary", () => {
    render(<TraceBlock block={investigationTrace} />);
    const trigger = screen.getByRole("button", { name: "Trace · 17 spans · 4 model calls · 11.4 s · $0.00758" });
    expect(trigger).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("table", { name: "Trace waterfall" })).not.toBeInTheDocument();
  });

  it("opens into one row per span, indented by depth, agents marked, model rows with tokens and cost", async () => {
    const user = userEvent.setup();
    render(<TraceBlock block={investigationTrace} />);
    await user.click(screen.getByRole("button", { name: /^Trace · / }));
    const table = screen.getByRole("table", { name: "Trace waterfall" });
    const rows = within(table).getAllByRole("row").slice(1); // the header row
    expect(rows).toHaveLength(17);
    expect(rows.filter((r) => r.getAttribute("data-span") === "agent")).toHaveLength(5);
    const planner = within(table).getByRole("row", { name: "invoke_agent planner, agent, 2.4 s" });
    expect(within(planner).getByText("plan · 4 tasks")).toBeInTheDocument();
    expect(within(planner).getByText("invoke_agent planner").parentElement?.style.paddingLeft).toBe("0.875rem");
    const model = rows[3]!;
    expect(model).toHaveAttribute("data-span", "model");
    expect(within(model).getByText("1,850 in · 320 out · $0.00208")).toBeInTheDocument();
    expect(within(model).getByText("chat deepseek.v3.2").parentElement?.style.paddingLeft).toBe("1.75rem");
    expect(screen.getByText(/Agent rows that overlap ran at the same time/)).toBeInTheDocument();
    expect(screen.getByText("4bf92f3577b34da6a3ce929d0e0e4736")).toBeInTheDocument();
  });

  it("places each bar at start / total and sizes it ms / total", async () => {
    expect(barGeometry(1000, 500, 4000)).toEqual({ left: 25, width: 12.5 });
    expect(barGeometry(0, 4000, 4000)).toEqual({ left: 0, width: 100 });
    expect(barGeometry(3900, 500, 4000)).toEqual({ left: 97.5, width: 2.5 }); // kept inside the track
    expect(barGeometry(10, 0, 4000).width).toBe(0.5); // never invisible
    expect(barGeometry(0, 10, 0)).toEqual({ left: 0, width: 100 });

    const user = userEvent.setup();
    render(<TraceBlock block={sqlTrace} />);
    await user.click(screen.getByRole("button", { name: /^Trace · / }));
    const tool = screen.getByRole("row", { name: "execute_tool governed_sql, tool, 210 ms" });
    const bar = tool.querySelector("[data-bar]") as HTMLElement;
    expect(Number(bar.dataset.left)).toBeCloseTo((1330 / 2444) * 100, 6);
    expect(Number(bar.dataset.width)).toBeCloseTo((210 / 2444) * 100, 6);
    expect(bar.style.left).toMatch(/^54\.41\d*%$/);
  });

  it("marks a failed span in red with its error type", async () => {
    const user = userEvent.setup();
    render(<TraceBlock block={investigationTrace} defaultOpen />);
    const failed = screen.getByRole("row", { name: "execute_tool retrieve, tool, 3.0 s, failed: ReadTimeout" });
    expect(failed).toHaveAttribute("data-error", "true");
    expect(within(failed).getByText("Error: ReadTimeout")).toHaveClass("text-bad");
    expect(failed.querySelector("[data-bar]")).toHaveClass("bg-bad");
    expect(screen.getAllByRole("row").filter((r) => r.getAttribute("data-error"))).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: /^Trace · / }));
    expect(screen.queryByRole("table", { name: "Trace waterfall" })).not.toBeInTheDocument();
  });

  it("says how many steps were left out", () => {
    const t = { ...investigationTrace, truncated: 6 };
    expect(traceSummary(t)).toBe("Trace · 23 spans · 4 model calls · 11.4 s · $0.00758");
    render(<TraceBlock block={t} defaultOpen />);
    expect(screen.getByText("6 more steps not shown.")).toBeInTheDocument();
  });

  it("no note when nothing was left out; durations read plainly", () => {
    render(<TraceBlock block={sqlTrace} defaultOpen />);
    expect(screen.queryByText(/not shown/)).not.toBeInTheDocument();
    expect(formatDuration(850)).toBe("850 ms");
    expect(formatDuration(4300)).toBe("4.3 s");
    expect(formatDuration(1000)).toBe("1.0 s");
  });

  it("is drawn by the block list under the answer, and on the Investigate page's answer view", () => {
    const { unmount } = render(<BlockList blocks={[...investigationAnswer.blocks, investigationTrace as Block]} />);
    expect(screen.getByRole("button", { name: /^Trace · 17 spans/ })).toBeInTheDocument();
    expect(document.querySelector("[data-block='trace']")).not.toBeNull();
    unmount();
    const state = { ...investigationAnswer, blocks: [...investigationAnswer.blocks, investigationTrace as Block] };
    render(<AnswerView run={{ status: "done", steps: [], state, error: null, mode: "agui" }} question="" hideSteps omit={["plan"]} />);
    expect(screen.getByRole("button", { name: /^Trace · 17 spans/ })).toBeInTheDocument();
    expect(screen.queryByText(/needs a newer version of this page/)).not.toBeInTheDocument();
  });
});
