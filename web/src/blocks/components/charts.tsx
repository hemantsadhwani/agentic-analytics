// The Recharts drawings, loaded on demand (React.lazy) so the first page load does not carry
// the chart library. Labels and axes use the short form (102.3M, display rounding only); the
// tooltip and the table twin show every digit as sent. Colours follow the series in a fixed
// order (index.css --series-1..6, validated), never the rank.
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  LabelList,
  Cell,
  Line,
  Pie,
  PieChart,
  XAxis,
  YAxis,
} from "recharts";
import type { Band, Bars, Line as LineBlock, Share } from "@/blocks/model";
import { formatCompact, formatNumber, formatPct } from "@agentic/console-kit/format";
import {
  ChartContainer,
  ChartLegend,
  ChartLegendContent,
  ChartTooltip,
  type ChartConfig,
} from "@agentic/console-kit/chart";

const SERIES = [
  "var(--series-1)",
  "var(--series-2)",
  "var(--series-3)",
  "var(--series-4)",
  "var(--series-5)",
  "var(--series-6)",
];
const fmt = (v: unknown) => (typeof v === "number" ? formatNumber(v) : "");
const short = (v: unknown) => (typeof v === "number" ? formatCompact(v) : "");
/** Value labels: the theme's text colour with a halo in the card colour, legible over lines,
 *  the band and the grid in light and dark. */
const LABEL = {
  fill: "var(--foreground)",
  fontSize: 12,
  style: {
    stroke: "var(--card)",
    strokeWidth: 4,
    paintOrder: "stroke",
    strokeLinejoin: "round",
  } as React.CSSProperties,
};
const TICK = { fill: "var(--muted-foreground)", fontSize: 12 };
/** The value scale starts at zero when every value is positive (an honest baseline); the top is
 *  rounded up to a nice tick by Recharts. */
const ZERO_BASED: [(min: number) => number, "auto"] = [
  (min) => Math.min(0, min),
  "auto",
];

/** A value-axis tick in the short form. `data-scale`: a scale mark, not a claim about the data
 *  (the number-integrity test skips it). */
function ValueTick(props: {
  x?: number;
  y?: number;
  payload?: { value?: unknown };
}) {
  const { x = 0, y = 0, payload } = props;
  return (
    <text
      x={x}
      y={y}
      dy="0.32em"
      textAnchor="end"
      data-scale=""
      fill={TICK.fill}
      fontSize={TICK.fontSize}
    >
      {short(payload?.value)}
    </text>
  );
}

type TipItem = {
  name?: unknown;
  value?: unknown;
  dataKey?: unknown;
  color?: string;
  payload?: Record<string, unknown>;
};

/** Tooltip: the category, then each series' name and value as sent. */
function Tip({
  active,
  payload,
  label,
  config,
}: {
  active?: boolean;
  payload?: TipItem[];
  label?: unknown;
  config: ChartConfig;
}) {
  if (!active || !payload?.length) return null;
  return (
    <div className="grid min-w-40 gap-1 rounded-lg border bg-popover px-2.5 py-1.5 text-xs text-popover-foreground shadow-xl">
      <div className="font-medium">{String(label ?? "")}</div>
      {payload
        .filter(
          (p) =>
            !/^p\d+$/.test(String(p.dataKey ?? "")) ||
            p.payload?.[`s${String(p.dataKey).slice(1)}`] == null,
        )
        .map((p, i) => {
          const key = String(p.dataKey ?? "");
          const name = config[key]?.label ?? String(p.name ?? key);
          const val = Array.isArray(p.value)
            ? p.value.map(fmt).join(" to ")
            : fmt(p.value);
          return (
            <div key={i} className="flex items-center justify-between gap-3">
              <span className="flex items-center gap-1.5 text-muted-foreground">
                <span
                  aria-hidden
                  className="size-2.5 rounded-[2px] bg-(--tip)"
                  style={{ "--tip": p.color } as React.CSSProperties}
                />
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
function CategoryTick(props: {
  x?: number;
  y?: number;
  payload?: { value?: unknown; index?: number };
  changePct?: (number | null)[] | null;
}) {
  const { x = 0, y = 0, payload, changePct } = props;
  const pct =
    payload?.index !== undefined ? changePct?.[payload.index] : undefined;
  const has = pct !== undefined && pct !== null;
  return (
    <text x={x - 6} y={y} textAnchor="end" className="fill-foreground text-xs">
      <tspan x={x - 6} dy={has ? "-0.2em" : "0.32em"}>
        {String(payload?.value ?? "")}
      </tspan>
      {has ? (
        <tspan
          x={x - 6}
          dy="1.25em"
          className={
            pct > 0
              ? "fill-good font-semibold"
              : pct < 0
                ? "fill-bad font-semibold"
                : "fill-muted-foreground"
          }
        >
          {(pct > 0 ? "▲ " : pct < 0 ? "▼ " : "") + formatPct(pct)}
        </tspan>
      ) : null}
    </text>
  );
}

export function BarsChart({ block }: { block: Bars }) {
  const n = block.series.length;
  const two = n >= 2;
  const config: ChartConfig = Object.fromEntries(
    block.series.map((s, i) => [
      `s${i}`,
      { label: s.name, color: SERIES[i % SERIES.length] },
    ]),
  );
  const data = block.labels.map((label, i) => {
    const row: Record<string, unknown> = { label, idx: i };
    block.series.forEach((s, j) => (row[`s${j}`] = s.values[i]));
    return row;
  });
  const rowH = n === 1 ? 40 : 18 * n + 24;
  const height = block.labels.length * rowH + (two ? 56 : 16);
  const width = labelWidth(block.labels);

  return (
    <ChartContainer
      config={config}
      className="aspect-auto w-full"
      style={{ height }}
      initialDimension={{ width: 640, height }}
    >
      <BarChart
        data={data}
        layout="vertical"
        margin={{ top: 4, right: 64, bottom: 4, left: 4 }}
        barGap={2}
        accessibilityLayer={false}
      >
        <CartesianGrid horizontal={false} stroke="var(--grid)" />
        <XAxis type="number" hide />
        <YAxis
          type="category"
          dataKey="label"
          width={width}
          tickLine={false}
          axisLine={false}
          interval={0}
          tick={<CategoryTick changePct={block.change_pct} />}
        />
        <ChartTooltip
          cursor={{ fill: "var(--muted)" }}
          content={<Tip config={config} />}
        />
        {block.series.map((_, i) => (
          <Bar
            key={i}
            dataKey={`s${i}`}
            fill={`var(--color-s${i})`}
            radius={4}
            isAnimationActive={false}
            maxBarSize={n === 1 ? 26 : 16}
          >
            <LabelList
              dataKey={`s${i}`}
              position="right"
              {...LABEL}
              formatter={short}
            />
          </Bar>
        ))}
        {two ? (
          <ChartLegend verticalAlign="top" content={<ChartLegendContent />} />
        ) : null}
      </BarChart>
    </ChartContainer>
  );
}

/** A point's value label, placed off the line: the first above and to the right, the last beside it,
 *  a dip below its point, every other point above. Placement compares neighbours only to
 *  choose a side; the text is the value as sent. */
function PointLabel(props: {
  x?: number | string;
  y?: number | string;
  index?: number;
  values: (number | null)[];
}) {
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
  if (last > 0 && i === 0) [anchor, dx, dy] = ["start", 6, -12];
  else if (last > 0 && i === last) [anchor, dx, dy] = ["start", 10, 4];
  else if (
    prev !== null &&
    prev !== undefined &&
    next !== null &&
    next !== undefined &&
    v < prev &&
    v < next
  )
    dy = 20;
  return (
    <text x={x + dx} y={y + dy} textAnchor={anchor} {...LABEL}>
      {formatCompact(v)}
    </text>
  );
}

/** "2013-11 and 2013-12": a list in words. */
const inWords = (xs: string[]) =>
  xs.length < 2
    ? xs.join("")
    : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`;

/** A measure over time. Periods that end after the data does (`partial_periods`, sent by the
 *  service) are drawn dashed with hollow points and named under the chart, so a month the data
 *  stops inside of never reads as a collapse. */
export function LineChartView({ block }: { block: LineBlock }) {
  const partial = new Set(block.partial_periods ?? []);
  const first = block.x.findIndex((x) => partial.has(x));
  const cut = first > 0 ? first : -1; // index of the first partial period, when a whole one precedes it
  const config: ChartConfig = Object.fromEntries(
    block.series.flatMap((s, i) => [
      [`s${i}`, { label: s.name, color: SERIES[i % SERIES.length] }],
      [
        `p${i}`,
        { label: `${s.name} (partial)`, color: SERIES[i % SERIES.length] },
      ],
    ]),
  );
  const data = block.x.map((x, i) => {
    const row: Record<string, unknown> = { x };
    block.series.forEach((s, j) => {
      const v = s.values[i];
      row[`a${j}`] = v;
      row[`s${j}`] = cut < 0 || i < cut ? v : null;
      row[`p${j}`] = cut >= 0 && i >= cut - 1 ? v : null;
    });
    return row;
  });
  const single = block.series.length === 1;
  // A partial tail is drawn with straight segments: a smoothed area would bulge past the dashed line.
  const curve = single && cut < 0 ? "monotone" : "linear";
  const labelled = single && block.x.length <= 8;
  const only = (values: (number | null)[], keep: (i: number) => boolean) =>
    values.map((v, i) => (keep(i) ? v : null));
  return (
    <div>
      <ChartContainer
        config={config}
        className="aspect-auto h-80 w-full"
        initialDimension={{ width: 640, height: 320 }}
      >
        <ComposedChart
          data={data}
          margin={{ top: 28, right: 56, bottom: 8, left: 8 }}
          accessibilityLayer={false}
        >
          <defs>
            <linearGradient id="area-s0" x1="0" y1="0" x2="0" y2="1">
              <stop
                offset="0%"
                stopColor="var(--series-1)"
                stopOpacity={0.28}
              />
              <stop
                offset="100%"
                stopColor="var(--series-1)"
                stopOpacity={0.02}
              />
            </linearGradient>
          </defs>
          <CartesianGrid vertical={false} stroke="var(--grid)" />
          <XAxis
            dataKey="x"
            tickLine={false}
            axisLine={{ stroke: "var(--border)" }}
            interval="preserveStartEnd"
            tick={TICK}
            padding={{ left: 28, right: 28 }}
          />
          <YAxis
            domain={ZERO_BASED}
            padding={{ top: 8 }}
            tick={<ValueTick />}
            tickLine={false}
            axisLine={false}
            width={52}
          />
          <ChartTooltip content={<Tip config={config} />} />
          {single ? (
            <Area
              dataKey="a0"
              type={curve}
              fill="url(#area-s0)"
              stroke="none"
              isAnimationActive={false}
              legendType="none"
              tooltipType="none"
            />
          ) : null}
          {block.series.map((s, i) => (
            <Line
              key={`s${i}`}
              dataKey={`s${i}`}
              type={curve}
              stroke={`var(--color-s${i})`}
              strokeWidth={2}
              dot={{
                r: 4,
                fill: `var(--color-s${i})`,
                stroke: "var(--card)",
                strokeWidth: 2,
              }}
              isAnimationActive={false}
              connectNulls={false}
            >
              {labelled ? (
                <LabelList
                  dataKey={`s${i}`}
                  content={
                    <PointLabel
                      values={only(s.values, (k) => cut < 0 || k < cut)}
                    />
                  }
                />
              ) : null}
            </Line>
          ))}
          {cut >= 0
            ? block.series.map((s, i) => (
                <Line
                  key={`p${i}`}
                  dataKey={`p${i}`}
                  type="linear"
                  stroke={`var(--color-s${i})`}
                  strokeWidth={2}
                  strokeDasharray="5 4"
                  dot={(props: { cx?: number; cy?: number; index?: number }) =>
                    props.index !== undefined &&
                    props.index >= cut &&
                    props.cx !== undefined &&
                    props.cy !== undefined ? (
                      <circle
                        key={props.index}
                        cx={props.cx}
                        cy={props.cy}
                        r={4}
                        fill="var(--card)"
                        stroke={`var(--color-s${i})`}
                        strokeWidth={2}
                      />
                    ) : (
                      <g key={props.index} />
                    )
                  }
                  isAnimationActive={false}
                  connectNulls={false}
                  legendType="none"
                >
                  {labelled ? (
                    <LabelList
                      dataKey={`p${i}`}
                      content={
                        <PointLabel values={only(s.values, (k) => k >= cut)} />
                      }
                    />
                  ) : null}
                </Line>
              ))
            : null}
          {block.series.length > 1 ? (
            <ChartLegend verticalAlign="top" content={<ChartLegendContent />} />
          ) : null}
        </ComposedChart>
      </ChartContainer>
      {partial.size ? (
        <p className="mt-1 text-xs text-muted-foreground">
          Dashed: {inWords(block.x.filter((x) => partial.has(x)))}{" "}
          {partial.size === 1 ? "is" : "are"} partial
          {block.data_to ? `, the data stops on ${block.data_to}` : ""}.
        </p>
      ) : null}
    </div>
  );
}

export function BandChart({ block }: { block: Band }) {
  const config: ChartConfig = {
    range: { label: block.interval ?? "Interval", color: "var(--band)" },
    value: { label: "Forecast", color: "var(--series-1)" },
    ...(block.actual
      ? { actual: { label: "Actual", color: "var(--series-2)" } }
      : {}),
  };
  const data = block.x.map((x, i) => ({
    x,
    range: [block.low[i] ?? null, block.high[i] ?? null],
    value: block.value[i] ?? null,
    actual: block.actual?.[i] ?? null,
  }));
  const labelled = block.x.length <= 8;
  return (
    <ChartContainer
      config={config}
      className="aspect-auto h-72 w-full"
      initialDimension={{ width: 640, height: 288 }}
    >
      <ComposedChart
        data={data}
        margin={{ top: 28, right: 40, bottom: 4, left: 8 }}
        accessibilityLayer={false}
      >
        <CartesianGrid vertical={false} stroke="var(--grid)" />
        <XAxis
          dataKey="x"
          tickLine={false}
          axisLine={{ stroke: "var(--border)" }}
          tick={TICK}
          padding={{ left: 28, right: 28 }}
        />
        <YAxis
          domain={ZERO_BASED}
          padding={{ top: 8 }}
          tick={<ValueTick />}
          tickLine={false}
          axisLine={false}
          width={52}
        />
        <ChartTooltip content={<Tip config={config} />} />
        {block.x.length > 1 ? (
          <Area
            dataKey="range"
            type="linear"
            fill="var(--color-range)"
            stroke="none"
            isAnimationActive={false}
          />
        ) : (
          // one period: an area needs two points, so the interval is a floating bar from low to high
          <Bar
            dataKey="range"
            fill="var(--color-range)"
            stroke="var(--series-1)"
            strokeOpacity={0.5}
            maxBarSize={48}
            isAnimationActive={false}
          />
        )}
        <Line
          dataKey="value"
          type="linear"
          stroke="var(--color-value)"
          strokeWidth={2}
          dot={{
            r: 4,
            fill: "var(--color-value)",
            stroke: "var(--card)",
            strokeWidth: 2,
          }}
          isAnimationActive={false}
        >
          {labelled ? (
            <LabelList
              dataKey="value"
              position="top"
              offset={10}
              {...LABEL}
              formatter={short}
            />
          ) : null}
        </Line>
        {block.actual ? (
          <Line
            dataKey="actual"
            type="linear"
            stroke="var(--color-actual)"
            strokeDasharray="6 4"
            strokeWidth={2}
            dot={{ r: 4 }}
            isAnimationActive={false}
          />
        ) : null}
        <ChartLegend verticalAlign="top" content={<ChartLegendContent />} />
      </ComposedChart>
    </ChartContainer>
  );
}

/** Each item's part of the total (blocks.py ``Share``): a ring with the total in the middle,
 *  and a list with the colour, name and percentage, so identity never rests on colour alone.
 *  A 2px card-coloured gap separates the segments. */
export function ShareChart({ block }: { block: Share }) {
  const config: ChartConfig = Object.fromEntries(
    block.labels.map((l, i) => [
      `p${i}`,
      { label: l, color: SERIES[i % SERIES.length] },
    ]),
  );
  const data = block.labels.map((label, i) => ({
    label,
    key: `p${i}`,
    value: block.values[i],
    pct: block.pct[i],
  }));
  return (
    <div className="flex flex-col items-center gap-3">
      <ChartContainer
        config={config}
        className="aspect-square h-48 w-48"
        initialDimension={{ width: 192, height: 192 }}
      >
        <PieChart accessibilityLayer={false}>
          <ChartTooltip
            content={({ active, payload }) => {
              const d = payload?.[0]?.payload as
                { label?: string; value?: number; pct?: number } | undefined;
              if (!active || !d) return null;
              return (
                <div className="rounded-lg border bg-popover px-2.5 py-1.5 text-xs text-popover-foreground shadow-xl">
                  <div className="font-medium">{d.label}</div>
                  <div className="font-mono tabular-nums">
                    {fmt(d.value)} · {d.pct}%
                  </div>
                </div>
              );
            }}
          />
          <Pie
            data={data}
            dataKey="value"
            nameKey="label"
            innerRadius="64%"
            outerRadius="98%"
            startAngle={90}
            endAngle={-270}
            stroke="var(--card)"
            strokeWidth={2}
            isAnimationActive={false}
          >
            {data.map((d, i) => (
              <Cell key={d.key} fill={SERIES[i % SERIES.length]} />
            ))}
          </Pie>
          <text
            x="50%"
            y="48%"
            textAnchor="middle"
            dominantBaseline="middle"
            className="fill-foreground text-lg font-bold"
          >
            {formatCompact(block.total)}
          </text>
          <text
            x="50%"
            y="60%"
            textAnchor="middle"
            dominantBaseline="middle"
            className="fill-muted-foreground text-xs"
          >
            Total
          </text>
        </PieChart>
      </ChartContainer>
      <ul className="grid w-full gap-1 text-sm">
        {data.map((d, i) => (
          <li key={d.key} className="flex items-center justify-between gap-3">
            <span className="flex min-w-0 items-center gap-2">
              <span
                aria-hidden
                className="size-2.5 shrink-0 rounded-[2px] bg-(--dot)"
                style={
                  { "--dot": SERIES[i % SERIES.length] } as React.CSSProperties
                }
              />
              <span className="truncate">{d.label}</span>
            </span>
            <span className="tabular-nums text-muted-foreground">{d.pct}%</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export default { BarsChart, LineChartView, BandChart, ShareChart };
