import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ALL, byCategory, byYear, canadaTile, clarify, compareFive, documents, forecastBand, refusedForecast } from "@/fixtures/answers";
import { BlockList, BlockView } from "./BlockList";
import type { AnswerState, Block } from "./model";
import { formatCompact, formatNumber } from "@agentic/console-kit/format";

const block = <T extends Block["type"]>(s: AnswerState, type: T) => s.blocks.find((b) => b.type === type) as Extract<Block, { type: T }>;

/** Every run of digits a container shows: text, aria-labels and SVG text alike. The value
 *  axis's tick marks (0, 5M, 10M) are a scale, not a claim about the data, so they are left out. */
function shownNumbers(el: HTMLElement): string[] {
  // text node by text node: adjacent table cells must not run together ("6,137,317.9" + "5,274,329.04")
  const texts: string[] = [];
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    if (n.parentElement?.closest("[data-scale]")) continue;
    texts.push(n.nodeValue ?? "");
  }
  el.querySelectorAll("[aria-label]").forEach((n) => texts.push(n.getAttribute("aria-label") ?? ""));
  const out: string[] = [];
  for (const t of texts) for (const m of t.matchAll(/\d[\d,]*(?:\.\d+)?/g)) out.push(m[0].replace(/,/g, ""));
  return out;
}

/** Every run of digits the block's JSON carries, numbers and strings alike. */
function carriedNumbers(state: AnswerState): Set<string> {
  const set = new Set<string>();
  const walk = (v: unknown) => {
    if (typeof v === "number") {
      set.add(String(Math.abs(v)));
      // its short display form (15.4M) is the same number, rounded for display
      for (const m of formatCompact(Math.abs(v)).matchAll(/\d[\d,]*(?:\.\d+)?/g)) set.add(m[0].replace(/,/g, ""));
    }
    else if (typeof v === "string") for (const m of v.matchAll(/\d+(?:\.\d+)?/g)) set.add(m[0]);
    else if (Array.isArray(v)) v.forEach(walk);
    else if (v && typeof v === "object") Object.values(v).forEach(walk);
  };
  walk(state);
  // digits inside a carried number are carried too (e.g. "2013" inside "2013-01-01")
  return set;
}

async function openAll(user: ReturnType<typeof userEvent.setup>) {
  for (const b of screen.queryAllByRole("button", { name: /show table/i })) await user.click(b);
  for (const b of screen.queryAllByRole("button", { name: /show the work/i })) await user.click(b);
}

describe("block components (real answer shapes)", () => {
  it("bars by category: title, every bar's value as sent, table twin behind Show table", async () => {
    const user = userEvent.setup();
    render(<BlockList blocks={byCategory.blocks} />);
    const fig = screen.getByRole("figure");
    expect(within(fig).getByText("Internet sales (USD) by Product Category")).toBeInTheDocument();
    const img = within(fig).getByRole("img");
    expect(img.getAttribute("aria-label")).toContain("Accessories: 668,241.53");
    expect(img.getAttribute("aria-label")).toContain("Bikes: 15,359,502.36");
    expect(img.getAttribute("aria-label")).toContain("Clothing: 323,806.45");
    expect(screen.queryByRole("table")).toBeNull();
    const show = screen.getByRole("button", { name: "Show table" });
    expect(show).toHaveAttribute("aria-expanded", "false");
    await user.click(show);
    const table = screen.getByRole("table");
    expect(within(table).getByText("15,359,502.36")).toBeInTheDocument();
    expect(within(table).getByText("EnglishProductCategoryName")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Hide table" })).toHaveAttribute("aria-expanded", "true");
    // one table only: the Table block became the chart's twin, not a second table
    expect(screen.getAllByRole("table")).toHaveLength(1);
  });

  it("bars draw with Recharts and label each bar with its value (lazy chunk)", async () => {
    const { container } = render(<BlockList blocks={byCategory.blocks} />);
    await screen.findAllByText(formatCompact(15359502.36), { selector: "text, tspan" }, { timeout: 4000 });
    expect(container.querySelectorAll(".recharts-bar-rectangle").length).toBeGreaterThanOrEqual(3);
  });

  it("line by year: x labels and values as sent", async () => {
    render(<BlockList blocks={byYear.blocks} />);
    const img = screen.getByRole("img");
    const alt = img.getAttribute("aria-label") ?? "";
    for (const part of ["2010 43,421.04", "2011 7,075,525.93", "2012 5,842,485.2", "2013 16,351,550.34", "2014 45,694.72"]) expect(alt).toContain(part);
    await screen.findAllByText(formatCompact(16351550.34), { selector: "text, tspan" }, { timeout: 4000 });
  });

  it("a partial last period is named under the line, and its value is still drawn", async () => {
    const line = byYear.blocks.find((b) => b.type === "line") as Block;
    render(<BlockList blocks={[{ ...line, partial_periods: ["2014"], data_to: "2014-01-28" } as Block]} />);
    await screen.findByText("Dashed: 2014 is partial, the data stops on 2014-01-28.", {}, { timeout: 4000 });
    await screen.findAllByText(formatCompact(45694.72), { selector: "text, tspan" }, { timeout: 4000 });
  });

  it("two-period compare: both series, the change per bar with a sign and an arrow, a legend", async () => {
    render(<BlockList blocks={compareFive.blocks} />);
    const alt = screen.getByRole("img").getAttribute("aria-label") ?? "";
    expect(alt).toContain("Mountain-200 Black, 38: 2013-01-01 to 2013-12-31 622,110.28, 2012-01-01 to 2012-12-31 445,064.12, change +39.8%");
    expect(alt).toContain("change -23.2%");
    await screen.findByText("▲ +39.8%", {}, { timeout: 4000 });
    expect(screen.getByText("▼ -23.2%")).toBeInTheDocument();
    // legend names the two periods (identity never by colour alone)
    expect(screen.getAllByText("2013-01-01 to 2013-12-31").length).toBeGreaterThan(0);
    expect(screen.getAllByText("2012-01-01 to 2012-12-31").length).toBeGreaterThan(0);
  });

  it("bars keep the order sent (no client-side sorting)", () => {
    render(<BlockList blocks={compareFive.blocks} />);
    const alt = screen.getByRole("img").getAttribute("aria-label") ?? "";
    const order = compareFive.blocks[1]!.type === "bars" ? (compareFive.blocks[1] as { labels: string[] }).labels : [];
    const positions = order.map((l) => alt.indexOf(l));
    expect(positions).toEqual([...positions].sort((a, b) => a - b));
  });

  it("one-row compare tile: value, earlier, change and percent as sent, direction in words", async () => {
    const user = userEvent.setup();
    render(<BlockList blocks={canadaTile.blocks} />);
    expect(screen.getByText(/^Canada/)).toBeInTheDocument();
    expect(screen.getByText("$6,137,317.9")).toBeInTheDocument();      // every digit, under the short form
    expect(screen.getByText("$5,274,329.04")).toBeInTheDocument();
    expect(screen.getByText("Up +$862,988.86")).toBeInTheDocument();
    expect(screen.getByText("+16.4%")).toBeInTheDocument();
    expect(screen.getByText(/Total sales \(USD\)/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Show table" }));
    expect(within(screen.getByRole("table")).getByText("SalesTerritoryCountry")).toBeInTheDocument();
  });

  it("documents answer: summary and three sources", () => {
    render(<BlockList blocks={documents.blocks} />);
    expect(screen.getByText(/HL Road Frame is the lightest/)).toBeInTheDocument();
    const items = screen.getAllByRole("listitem");
    expect(items.map((i) => i.textContent)).toEqual([
      "Source: Road frames: specifications (road-frames)",
      "Source: HL Road Frame: product sheet (hl-road-frame)",
      "Source: Frame materials and weights (frame-materials)",
    ]);
  });

  it("refused forecast: a plain notice, then a 'units sold' choice that asks the rephrased question", async () => {
    const user = userEvent.setup();
    const onChoice = vi.fn();
    render(<BlockList blocks={refusedForecast.blocks} onChoice={onChoice} />);
    expect(screen.getByText("Refused")).toBeInTheDocument();
    expect(screen.getByText("Forecasts are in units sold, not dollars.")).toBeInTheDocument();
    expect(screen.getByText("You could ask instead:")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "units sold" }));
    expect(onChoice).toHaveBeenCalledWith(expect.objectContaining({ question: "What is the forecast for Bikes in Germany next quarter in units sold?" }));
    expect(screen.queryByRole("figure")).toBeNull();
  });

  it("clarifying question: metric choices", async () => {
    const user = userEvent.setup();
    const onChoice = vi.fn();
    render(<BlockList blocks={clarify.blocks} onChoice={onChoice} />);
    await user.click(screen.getByRole("button", { name: "Gross margin (%)" }));
    expect(onChoice).toHaveBeenCalledWith(expect.objectContaining({ metric: "gross_margin_pct" }));
  });

  it("forecast band: values with their interval; a one-point band still draws", async () => {
    render(<BlockList blocks={forecastBand.blocks} />);
    expect(screen.getByRole("img").getAttribute("aria-label")).toContain("2014-02: 412 (351 to 478)");
    expect(screen.getByText(/units sold · p10 to p90 \(80% interval\)/)).toBeInTheDocument();
    const band = block(forecastBand, "band");
    const one = { ...band, x: ["2014-02"], value: [412], low: [351], high: [478] };
    const { container } = render(<BlockView block={one} />);
    await screen.findAllByText("412", { selector: "text, tspan" }, { timeout: 4000 });
    expect(container.querySelector(".recharts-bar-rectangle, .recharts-rectangle")).not.toBeNull();
  });

  it("'Understood as' is open by default, right after the answer's words", () => {
    const { container } = render(<BlockList blocks={byCategory.blocks} />);
    const box = screen.getByRole("region", { name: "Understood as" });
    expect(box).toBeVisible();
    expect(within(box).getByText("“internet sales”")).toBeInTheDocument();
    expect(within(box).getByText("Internet sales (USD)")).toBeInTheDocument();
    expect(within(box).getByText("Governed metric")).toBeInTheDocument();
    expect(within(box).getByText("Time rule")).toBeInTheDocument();
    // order: summary, then Understood as, then the chart
    const order = [...container.querySelectorAll("[data-block], section[aria-label='Understood as']")].map((e) => e.getAttribute("data-block") ?? "understood");
    expect(order.slice(0, 3)).toEqual(["summary", "understood", "bars"]);
    // and only once: not repeated inside the collapsed working
    expect(screen.getAllByText("“internet sales”")).toHaveLength(1);
  });

  it("a refusal with understood lines shows them after the notice", () => {
    const blocks = [...refusedForecast.blocks, { type: "working", route: "forecast", understood: [{ words: "Mountain Bikes", meaning: "product subcategory Mountain Bikes", detail: "", source: "knowledge graph" }] }] as Block[];
    render(<BlockList blocks={blocks} />);
    expect(within(screen.getByRole("region", { name: "Understood as" })).getByText("Knowledge graph")).toBeInTheDocument();
  });

  it("a truncated table says how many rows it shows, as before", () => {
    const rows = Array.from({ length: 50 }, (_, i) => [`p${i}`, i]);
    render(<BlockList blocks={[{ type: "table", columns: ["product", "units"], rows, truncated: true }]} />);
    expect(screen.getByText("First 50 rows shown.")).toBeInTheDocument();
  });

  it("Show the work is collapsed, then shows route, query, check, model, cost", async () => {
    const user = userEvent.setup();
    render(<BlockList blocks={byCategory.blocks} />);
    expect(screen.queryByText(/SELECT DimProductCategory/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Show the work" }));
    expect(screen.getByText(/one read-only SQL query/)).toBeInTheDocument();
    expect(screen.getByText(/SELECT DimProductCategory/)).toBeInTheDocument();
    expect(screen.getByText("Number check: 3 number(s), all traced to the rows.")).toBeInTheDocument();
    expect(screen.getByText("Cost: $0.00025864")).toBeInTheDocument();
    expect(screen.getByText("Time: 2,444 ms")).toBeInTheDocument();
  });

  it("forecast working shows the tool pick", async () => {
    const user = userEvent.setup();
    render(<BlockList blocks={forecastBand.blocks} />);
    await user.click(screen.getByRole("button", { name: "Show the work" }));
    expect(screen.getByText(/get_forecast \{"category":"Bikes","region":"Germany","horizon":3\}/)).toBeInTheDocument();
  });

  it("an unknown block type gets a quiet fallback, never a crash", () => {
    const blocks = [{ type: "approval", gate: "x" }, ...documents.blocks] as unknown as Block[];
    render(<BlockList blocks={blocks} />);
    expect(screen.getByText(/needs a newer version of this page/)).toBeInTheDocument();
    expect(screen.getByText(/HL Road Frame is the lightest/)).toBeInTheDocument();
  });

  it("text is text: HTML in a block is shown literally, never parsed", () => {
    const { container } = render(<BlockList blocks={[{ type: "summary", text: '<img src=x onerror="alert(1)"><b>bold</b>', checked: null }]} />);
    expect(container.querySelector("img, b")).toBeNull();
    expect(screen.getByText('<img src=x onerror="alert(1)"><b>bold</b>')).toBeInTheDocument();
  });
});

describe("who wrote the answer (Summary.written_by, Check.used)", () => {
  const summary = (over: Partial<Extract<Block, { type: "summary" }>>): Block => ({ type: "summary", text: "An answer.", checked: null, ...over });

  it("code wrote it after the model's sentence failed: a neutral line, never 'number check failed'", () => {
    render(<BlockList blocks={[summary({ written_by: "code", model_text_rejected: true })]} />);
    expect(screen.getByText(/Code wrote this answer from the rows; the model's wording did not pass the check\./)).toBeInTheDocument();
    expect(screen.queryByText(/number check failed/i)).toBeNull();
  });

  it("a plain template answer (one row, or a forecast over months) says code wrote it", () => {
    render(<BlockList blocks={[summary({ written_by: "code" })]} />);
    expect(screen.getByText(/^\s*Code wrote this answer from the rows\.$/)).toBeInTheDocument();
    expect(screen.queryByText(/did not pass/)).toBeNull();
  });

  it("a quoted passage after the model failed says so", () => {
    render(<BlockList blocks={[summary({ written_by: "quote", model_text_rejected: true })]} />);
    expect(screen.getByText(/Quoted from the document as written; the model's wording did not pass the check\./)).toBeInTheDocument();
    expect(screen.queryByText(/number check failed/i)).toBeNull();
  });

  it("the model's checked sentence keeps the green line; an older failed body keeps the red one", () => {
    const { unmount } = render(<BlockList blocks={[summary({ written_by: "model", checked: true })]} />);
    expect(screen.getByText(/Every number in this answer was checked against the data\./)).toBeInTheDocument();
    unmount();
    render(<BlockList blocks={[summary({ checked: false })]} />);
    expect(screen.getByText(/The number check failed for this answer\./)).toBeInTheDocument();
  });

  it("Show the work says the failed check was on a sentence that was not used", async () => {
    const user = userEvent.setup();
    const working = forecastBand.blocks.find((b) => b.type === "working") as Extract<Block, { type: "working" }>;
    const failed = { ...working, route: "sql", check: { ok: false, numbers_checked: 1, unsupported: ["12345"], used: false } };
    const hedge = { ...working, route: "forecast", check: { ok: true, numbers_checked: 3, unsupported: [], used: false } };
    render(<BlockList blocks={[summary({ written_by: "code", model_text_rejected: true }), failed, hedge]} />);
    for (const b of screen.getAllByRole("button", { name: /show the work/i })) await user.click(b);
    expect(screen.getByText("The model's sentence was not used (it failed the number check: 12345); code wrote the answer from the rows instead.")).toBeInTheDocument();
    expect(screen.getByText("The model's sentence was not used (it passed the number check but not the forecast wording rule); code wrote the answer from the rows instead.")).toBeInTheDocument();
    expect(screen.queryByText(/^Number check failed/)).toBeNull();
  });
});

describe("the page never computes a number", () => {
  for (const [name, state] of Object.entries(ALL)) {
    it(`${name}: every number shown is a number the block carries`, async () => {
      const user = userEvent.setup();
      const { container } = render(<BlockList blocks={state.blocks} />);
      await openAll(user);
      // wait for the lazy chart chunk to draw its value labels, so the SVG text is checked too
      if (state.blocks.some((b) => ["bars", "line", "band"].includes(b.type))) {
        await waitFor(() => expect(container.querySelector(".recharts-label-list text")).not.toBeNull(), { timeout: 4000 });
      }
      const carried = carriedNumbers(state);
      const derived = shownNumbers(container).filter((n) => !carried.has(n));
      expect(derived).toEqual([]);
    });
  }

  it("a value with many decimals keeps every digit (no rounding)", () => {
    expect(formatNumber(0.00025864)).toBe("0.00025864");
    expect(formatNumber(15359502.36)).toBe("15,359,502.36");
    expect(formatNumber(1234567.891234)).toBe("1,234,567.891234");
  });
});
