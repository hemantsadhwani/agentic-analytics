// The Recharts drawings, loaded on demand (React.lazy) so the first page load does not carry
// the chart library. Value axes carry no tick numbers: a tick such as "4,000,000" would be a
// number the page made up. Values are direct labels on the marks and in the tooltip, all
// as sent; the table twin has every one.
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  LabelList,
  Line,
  LineChart,
  XAxis,
  YAxis,
} from "recharts";
import type { Band, Bars, Line as LineBlock } from "@/blocks/model";
import { formatNumber, formatPct } from "@/blocks/format";
import { ChartContainer, ChartLegend, ChartLegendContent, ChartTooltip, type ChartConfig } from "@/components/ui/chart";

const SERIES = ["var(--series-1)", "var(--series-2)", "var(--muted-foreground)"];
const fmt = (v: unknown) => (typeof v === "number" ? formatNumber(v) : "");
/** Value labels: the theme's text colour with a halo in the card colour, legible over lines,
 *  the band and the grid in light and dark. */
const LABEL = { fill: "var(--foreground)", fontSize: 12, style: { stroke: "var(--card)", strokeWidth: 4, paintOrder: "stroke", strokeLinejoin: "round" } as React.CSSProperties };
const TICK = { fill: "var(--muted-foreground)", fontSize: 12 };
/** The value scale starts at zero when every value is positive (an honest baseline), and
 *  leaves room above the top point for its label. It draws no tick numbers. */
const ZERO_BASED: [(min: number) => number, (max: number) => number] = [(min) => Math.min(0, min), (max) => max];

type TipItem = { name?: unknown; value?: unknown; dataKey?: unknown; color?: string; payload?: Record<string, unknown> };

/** Tooltip: the category, then each series' name and value as sent. */
function Tip({ active, payload, label, config }: { active?: boolean; payload?: TipItem[]; label?: unknown; config: ChartConfig }) {
  if (!active || !payload?.length) return null;
  return (
    <div className="grid min-w-40 gap-1 rounded-lg border bg-popover px-2.5 py-1.5 text-xs text-popover-foreground shadow-xl">
      <div className="font-medium">{String(label ?? "")}</div>
      {payload.map((p, i) => {
        const key = String(p.dataKey ?? "");
        const name = config[key]?.label ?? String(p.name ?? key);
        const val = Array.isArray(p.value) ? p.value.map(fmt).join(" to ") : fmt(p.value);
        return (
          <div key={i} className="flex items-center justify-between gap-3">
            <span className="flex items-center gap-1.5 text-muted-foreground">
              <span aria-hidden className="size-2.5 rounded-[2px] bg-(--tip)" style={{ "--tip": p.color } as React.CSSProperties} />
              {name}
            </span>
            <span className="font-mono tabular-nums">{val}</span>
          </div>
        );
      })}
    </div>
  );
}

function labelWidth(labels: string[]) {
  const longest = labels.reduce((m, l) => Math.max(m, l.length), 0);
  return Math.min(220, Math.max(64, longest * 7 + 12));
}

/** The category name, and under it the change the service sent for that row (arrow + sign +
 *  number, so the direction never rests on colour alone). */
function CategoryTick(props: { x?: number; y?: number; payload?: { value?: unknown; index?: number }; changePct?: (number | null)[] | null }) {
  const { x = 0, y = 0, payload, changePct } = props;
  const pct = payload?.index !== undefined ? changePct?.[payload.index] : undefined;
  const has = pct !== undefined && pct !== null;
  return (
    <text x={x - 6} y={y} textAnchor="end" className="fill-foreground text-xs">
      <tspan x={x - 6} dy={has ? "-0.2em" : "0.32em"}>
        {String(payload?.value ?? "")}
      </tspan>
      {has ? (
        <tspan x={x - 6} dy="1.25em" className={pct > 0 ? "fill-good font-semibold" : pct < 0 ? "fill-bad font-semibold" : "fill-muted-foreground"}>
          {(pct > 0 ? "▲ " : pct < 0 ? "▼ " : "") + formatPct(pct)}
        </tspan>
      ) : null}
    </text>
  );
}

export function BarsChart({ block }: { block: Bars }) {
  const two = block.series.length === 2;
  const config: ChartConfig = Object.fromEntries(block.series.map((s, i) => [`s${i}`, { label: s.name, color: SERIES[i] }]));
  const data = block.labels.map((label, i) => {
    const row: Record<string, unknown> = { label, idx: i };
    block.series.forEach((s, j) => (row[`s${j}`] = s.values[i]));
    return row;
  });
  const rowH = two ? 60 : 38;
  const height = block.labels.length * rowH + (two ? 56 : 16);
  const width = labelWidth(block.labels);

  return (
    <ChartContainer config={config} className="aspect-auto w-full" style={{ height }} initialDimension={{ width: 640, height }}>
      <BarChart data={data} layout="vertical" margin={{ top: 4, right: 96, bottom: 4, left: 4 }} barGap={2} accessibilityLayer={false}>
        <CartesianGrid horizontal={false} stroke="var(--grid)" />
        <XAxis type="number" hide />
        <YAxis type="category" dataKey="label" width={width} tickLine={false} axisLine={false} interval={0} tick={<CategoryTick changePct={block.change_pct} />} />
        <ChartTooltip cursor={{ fill: "var(--muted)" }} content={<Tip config={config} />} />
        {block.series.map((_, i) => (
          <Bar key={i} dataKey={`s${i}`} fill={`var(--color-s${i})`} radius={4} isAnimationActive={false} maxBarSize={24}>
            <LabelList dataKey={`s${i}`} position="right" {...LABEL} formatter={fmt} />
          </Bar>
        ))}
        {two ? <ChartLegend verticalAlign="top" content={<ChartLegendContent />} /> : null}
      </BarChart>
    </ChartContainer>
  );
}

/** A point's value label, placed off the line: the first and last beside their point (outward),
 *  a dip below its point, every other point above. Placement compares neighbours only to
 *  choose a side; the text is the value as sent. */
function PointLabel(props: { x?: number | string; y?: number | string; index?: number; values: (number | null)[] }) {
  const { values } = props;
  const i = props.index ?? 0;
  const x = Number(props.x ?? 0);
  const y = Number(props.y ?? 0);
  const v = values[i];
  if (v === null || v === undefined) return null;
  const last = values.length - 1;
  const prev = values[i - 1];
  const next = values[i + 1];
  let anchor: "start" | "middle" | "end" = "middle";
  let dx = 0;
  let dy = -12;
  if (last > 0 && i === 0) [anchor, dx, dy] = ["end", -10, 4];
  else if (last > 0 && i === last) [anchor, dx, dy] = ["start", 10, 4];
  else if (prev !== null && prev !== undefined && next !== null && next !== undefined && v < prev && v < next) dy = 20;
  return (
    <text x={x + dx} y={y + dy} textAnchor={anchor} {...LABEL}>
      {formatNumber(v)}
    </text>
  );
}

export function LineChartView({ block }: { block: LineBlock }) {
  const config: ChartConfig = Object.fromEntries(block.series.map((s, i) => [`s${i}`, { label: s.name, color: SERIES[i] ?? SERIES[2] }]));
  const data = block.x.map((x, i) => {
    const row: Record<string, unknown> = { x };
    block.series.forEach((s, j) => (row[`s${j}`] = s.values[i]));
    return row;
  });
  const labelled = block.series.length === 1 && block.x.length <= 8;
  return (
    <ChartContainer config={config} className="aspect-auto h-72 w-full" initialDimension={{ width: 640, height: 288 }}>
      <LineChart data={data} margin={{ top: 28, right: 88, bottom: 8, left: 88 }} accessibilityLayer={false}>
        <CartesianGrid vertical={false} stroke="var(--grid)" />
        <XAxis dataKey="x" tickLine={false} axisLine={{ stroke: "var(--border)" }} interval="preserveStartEnd" tick={TICK} />
        <YAxis hide domain={ZERO_BASED} padding={{ top: 8 }} />
        <ChartTooltip content={<Tip config={config} />} />
        {block.series.map((_, i) => (
          <Line
            key={i}
            dataKey={`s${i}`}
            type="linear"
            stroke={`var(--color-s${i})`}
            strokeWidth={2}
            strokeDasharray={i === 1 ? "6 4" : undefined}
            dot={{ r: 4, fill: `var(--color-s${i})`, stroke: "var(--card)", strokeWidth: 2 }}
            isAnimationActive={false}
            connectNulls={false}
          >
            {labelled ? <LabelList dataKey={`s${i}`} content={<PointLabel values={block.series[i]?.values ?? []} />} /> : null}
          </Line>
        ))}
        {block.series.length > 1 ? <ChartLegend verticalAlign="top" content={<ChartLegendContent />} /> : null}
      </LineChart>
    </ChartContainer>
  );
}

export function BandChart({ block }: { block: Band }) {
  const config: ChartConfig = {
    range: { label: block.interval ?? "Interval", color: "var(--band)" },
    value: { label: "Forecast", color: "var(--series-1)" },
    ...(block.actual ? { actual: { label: "Actual", color: "var(--series-2)" } } : {}),
  };
  const data = block.x.map((x, i) => ({
    x,
    range: [block.low[i] ?? null, block.high[i] ?? null],
    value: block.value[i] ?? null,
    actual: block.actual?.[i] ?? null,
  }));
  const labelled = block.x.length <= 8;
  return (
    <ChartContainer config={config} className="aspect-auto h-72 w-full" initialDimension={{ width: 640, height: 288 }}>
      <ComposedChart data={data} margin={{ top: 28, right: 48, bottom: 4, left: 48 }} accessibilityLayer={false}>
        <CartesianGrid vertical={false} stroke="var(--grid)" />
        <XAxis dataKey="x" tickLine={false} axisLine={{ stroke: "var(--border)" }} tick={TICK} />
        <YAxis hide domain={ZERO_BASED} padding={{ top: 8 }} />
        <ChartTooltip content={<Tip config={config} />} />
        {block.x.length > 1 ? (
          <Area dataKey="range" type="linear" fill="var(--color-range)" stroke="none" isAnimationActive={false} />
        ) : (
          // one period: an area needs two points, so the interval is a floating bar from low to high
          <Bar dataKey="range" fill="var(--color-range)" stroke="var(--series-1)" strokeOpacity={0.5} maxBarSize={48} isAnimationActive={false} />
        )}
        <Line dataKey="value" type="linear" stroke="var(--color-value)" strokeWidth={2} dot={{ r: 4, fill: "var(--color-value)", stroke: "var(--card)", strokeWidth: 2 }} isAnimationActive={false}>
          {labelled ? <LabelList dataKey="value" position="top" offset={10} {...LABEL} formatter={fmt} /> : null}
        </Line>
        {block.actual ? (
          <Line dataKey="actual" type="linear" stroke="var(--color-actual)" strokeDasharray="6 4" strokeWidth={2} dot={{ r: 4 }} isAnimationActive={false} />
        ) : null}
        <ChartLegend verticalAlign="top" content={<ChartLegendContent />} />
      </ComposedChart>
    </ChartContainer>
  );
}

export default { BarsChart, LineChartView, BandChart };
