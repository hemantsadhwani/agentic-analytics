// Formatting only. The page never computes a number: no rounding, no totals, no ratios.
// A number is shown with every digit it arrived with; only thousands separators and a sign
// are added. Values the service already rounded stay rounded as the service rounded them.

const GROUP = /\B(?=(\d{3})+(?!\d))/g;

/** 15359502.36 -> "15,359,502.36"; 0.00025864 -> "0.00025864"; "2013" stays "2013". */
export function formatNumber(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (typeof v !== "number") return String(v);
  if (!Number.isFinite(v)) return String(v);
  const s = String(v); // the shortest text that reads back as the same number
  if (/e/i.test(s)) return s; // very large or very small: shown as sent
  const neg = s.startsWith("-");
  const [int = "", frac] = (neg ? s.slice(1) : s).split(".");
  return (neg ? "-" : "") + int.replace(GROUP, ",") + (frac !== undefined ? "." + frac : "");
}

/** A change, with its sign: 862988.86 -> "+862,988.86"; -23.2 -> "-23.2". */
export function formatSigned(v: number): string {
  return v > 0 ? "+" + formatNumber(v) : formatNumber(v);
}

/** A percentage the service already computed: 16.4 -> "+16.4%". Never multiplied. */
export function formatPct(v: number): string {
  return formatSigned(v) + "%";
}

/** Money cost as sent, with a dollar sign: 0.00025864 -> "$0.00025864". */
export function formatUsd(v: number): string {
  return "$" + formatNumber(v);
}

export function direction(v: number | null | undefined): "up" | "down" | "flat" | null {
  if (v === null || v === undefined) return null;
  return v > 0 ? "up" : v < 0 ? "down" : "flat";
}

/** A truncated table, worded as the old page did: "First 50 rows shown." The count is the
 *  number of rows the block carries (the service sends the first rows only). */
export function truncatedNote(rowsSent: number): string {
  return rowsSent > 0 ? `First ${rowsSent} rows shown.` : "Only the first rows were sent; the result has more.";
}

/** Short display form for chart labels, axes and tiles: 102335515.04 -> "102.3M";
 *  7473759 -> "7.47M"; 15672 -> "15.7K"; 940 -> "940"; 0.42 -> "0.42". Display rounding only. */
export function formatCompact(v: unknown): string {
  if (v === null || v === undefined) return "";
  if (typeof v !== "number" || !Number.isFinite(v)) return String(v);
  const a = Math.abs(v);
  const units: [number, string][] = [[1e12, "T"], [1e9, "B"], [1e6, "M"], [1e3, "K"]];
  for (const [n, s] of units) {
    if (a >= n) {
      const x = v / n;
      const digits = Math.abs(x) >= 100 ? 1 : Math.abs(x) >= 10 ? 1 : 2;
      return trim(x.toFixed(digits)) + s;
    }
  }
  if (a >= 100) return formatNumber(Math.round(v));
  return trim(v.toFixed(a >= 10 ? 1 : 2));
}

const trim = (s: string) => (s.includes(".") ? s.replace(/\.?0+$/, "") : s);
