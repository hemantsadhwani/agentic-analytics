// Text alternatives and table twins for chart blocks. Both only re-arrange values the block
// carries; nothing is summed, compared or rounded.
import type { Band, Bars, Line, Share, Tile } from "./model";
import { formatNumber as f, formatPct } from "@agentic/console-kit/format";
import type { Twin } from "@agentic/console-kit/chart-frame";

const v = (x: number | null | undefined) => (x === null || x === undefined ? "no value" : f(x));

export function barsAlt(b: Bars): string {
  const items = b.labels.map((label, i) => {
    const pct = b.change_pct?.[i];
    if (b.series.length > 1) {
      return `${label}: ` + b.series.map((s) => `${s.name} ${v(s.values[i])}`).join(", ") +
        (pct !== null && pct !== undefined ? `, change ${formatPct(pct)}` : "");
    }
    return `${label}: ${v(b.series[0]?.values[i])}`;
  });
  const more = b.more ? ` ${f(b.more)} more rows are in the table.` : "";
  return `${b.title}. Bar chart, bars in the order sent. ${items.join("; ")}.${more}`;
}

export function lineAlt(b: Line): string {
  const parts = b.series.map((s) => `${s.name}: ` + b.x.map((x, i) => `${x} ${v(s.values[i])}`).join(", "));
  return `${b.title}. Line chart over ${b.x_label}. ${parts.join(". ")}.`;
}

export function bandAlt(b: Band): string {
  const items = b.x.map((x, i) =>
    `${x}: ${v(b.value[i])} (${v(b.low[i])} to ${v(b.high[i])})` + (b.actual ? `, actual ${v(b.actual[i])}` : ""));
  return `${b.title}. Forecast with ${b.interval ?? "its interval"}. ${items.join("; ")}.`;
}

export function barsTwin(b: Bars): Twin {
  const columns = [b.category, ...b.series.map((s) => s.name), ...(b.change_pct ? ["change %"] : [])];
  const rows = b.labels.map((l, i) => [l, ...b.series.map((s) => s.values[i] ?? null), ...(b.change_pct ? [b.change_pct[i] ?? null] : [])]);
  return { columns, rows };
}

export function lineTwin(b: Line): Twin {
  return { columns: [b.x_label, ...b.series.map((s) => s.name)], rows: b.x.map((x, i) => [x, ...b.series.map((s) => s.values[i] ?? null)]) };
}

export function bandTwin(b: Band): Twin {
  return {
    columns: [b.x_label, "low", "forecast", "high", ...(b.actual ? ["actual"] : [])],
    rows: b.x.map((x, i) => [x, b.low[i] ?? null, b.value[i] ?? null, b.high[i] ?? null, ...(b.actual ? [b.actual[i] ?? null] : [])]),
  };
}

export function tileTwin(b: Tile): Twin {
  const cols: string[] = [b.measure ?? "value"];
  const row: unknown[] = [b.value];
  const add = (name: string, value: number | null | undefined) => {
    if (value === null || value === undefined) return;
    cols.push(name);
    row.push(value);
  };
  add("earlier", b.earlier);
  add("change", b.change);
  add("change %", b.change_pct);
  return { columns: ["", ...cols], rows: [[b.label, ...row]] };
}

export function shareAlt(b: Share): string {
  const items = b.labels.map((l, i) => `${l} ${b.pct[i]}% (${v(b.values[i])})`);
  return `${b.title}. Ring chart, total ${f(b.total)}. ${items.join("; ")}.`;
}

export function shareTwin(b: Share): Twin {
  return { columns: ["item", b.measure ?? "value", "share %"], rows: b.labels.map((l, i) => [l, b.values[i] ?? null, b.pct[i] ?? null]) };
}
