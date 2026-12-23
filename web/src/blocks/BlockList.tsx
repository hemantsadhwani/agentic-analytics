// The block registry: one component per block type in blocks.py; an unknown type gets a quiet
// fallback. Blocks are drawn in the order the service sent them. A chart and the Table that
// follows it are one figure: the table becomes the chart's "Show table" twin.
import { NamesBlock } from "./components/NamesBlock";
import { DataNotesBlock } from "./components/DataNotesBlock";
import { FindingBlock } from "./components/FindingBlock";
import { PlanBlock } from "./components/PlanBlock";
import { lazy, Suspense } from "react";
import type { Band, Bars, Block, Choice, Line, Share, Table, Tile, Working } from "./model";
import { bandAlt, bandTwin, barsAlt, barsTwin, lineAlt, lineTwin, shareAlt, shareTwin, tileTwin } from "./alt";
import { ChartFrame, type Twin } from "@agentic/console-kit/chart-frame";
import { TwinToggle } from "@agentic/console-kit/twin-toggle";
import { formatNumber } from "@agentic/console-kit/format";
import { KpisBlock } from "./components/KpisBlock";
import { NoticeBlock } from "./components/NoticeBlock";
import { QuestionBlock } from "./components/QuestionBlock";
import { SourcesBlock } from "./components/SourcesBlock";
import { SummaryBlock } from "./components/SummaryBlock";
import { TableBlock } from "./components/TableBlock";
import { TileBlock } from "./components/TileBlock";
import { TraceBlock } from "./components/TraceBlock";
import { UnderstoodBox } from "./components/UnderstoodBox";
import { UnknownBlock } from "./components/UnknownBlock";
import { WorkingBlock } from "./components/WorkingBlock";

const BarsChart = lazy(() => import("./components/charts").then((m) => ({ default: m.BarsChart })));
const LineChartView = lazy(() => import("./components/charts").then((m) => ({ default: m.LineChartView })));
const BandChart = lazy(() => import("./components/charts").then((m) => ({ default: m.BandChart })));
const ShareChart = lazy(() => import("./components/charts").then((m) => ({ default: m.ShareChart })));

const Drawing = () => <p className="py-6 text-center text-sm text-muted-foreground">Drawing the chart…</p>;

const fromTable = (t: Table | undefined): Twin | undefined =>
  t ? { columns: t.columns, rows: t.rows, truncated: t.truncated } : undefined;

export function BarsBlock({ block, twin }: { block: Bars; twin?: Table }) {
  return (
    <ChartFrame title={block.title} measure={block.measure} alt={barsAlt(block)} twin={fromTable(twin) ?? barsTwin(block)}>
      <Suspense fallback={<Drawing />}>
        <BarsChart block={block} />
      </Suspense>
      {block.more ? (
        <p className="text-xs text-muted-foreground">The chart shows the first bars; {formatNumber(block.more)} more rows are in the table.</p>
      ) : null}
    </ChartFrame>
  );
}

export function LineBlock({ block, twin }: { block: Line; twin?: Table }) {
  return (
    <ChartFrame title={block.title} measure={block.measure} alt={lineAlt(block)} twin={fromTable(twin) ?? lineTwin(block)}>
      <Suspense fallback={<Drawing />}>
        <LineChartView block={block} />
      </Suspense>
    </ChartFrame>
  );
}

export function BandBlock({ block, twin }: { block: Band; twin?: Table }) {
  return (
    <ChartFrame
      title={block.title}
      measure={[block.measure, block.interval].filter(Boolean).join(" · ") || null}
      alt={bandAlt(block)}
      twin={fromTable(twin) ?? bandTwin(block)}
    >
      <Suspense fallback={<Drawing />}>
        <BandChart block={block} />
      </Suspense>
    </ChartFrame>
  );
}

export function ShareBlock({ block }: { block: Share }) {
  return (
    <ChartFrame title={block.title} measure={block.basis} alt={shareAlt(block)} twin={shareTwin(block)}>
      <Suspense fallback={<Drawing />}>
        <ShareChart block={block} />
      </Suspense>
    </ChartFrame>
  );
}

function TileWithTwin({ block, twin }: { block: Tile; twin?: Table }) {
  const t = fromTable(twin) ?? tileTwin(block);
  return (
    <div className="space-y-2">
      <TileBlock block={block} />
      <TwinToggle twin={t} caption={`${block.label}: the row behind this number`} />
    </div>
  );
}

const CHARTS = new Set(["bars", "line", "band", "tile", "names"]);

export function BlockView({ block, twin, onChoice }: { block: Block; twin?: Table; onChoice?: (c: Choice) => void }) {
  switch (block.type) {
    case "summary":
      return <SummaryBlock block={block} />;
    case "kpis":
      return <KpisBlock block={block} />;
    case "share":
      return <ShareBlock block={block} />;
    case "names":
      return <NamesBlock block={block} twin={twin} />;
    case "tile":
      return <TileWithTwin block={block} twin={twin} />;
    case "bars":
      return <BarsBlock block={block} twin={twin} />;
    case "line":
      return <LineBlock block={block} twin={twin} />;
    case "band":
      return <BandBlock block={block} twin={twin} />;
    case "table":
      return <TableBlock block={block} />;
    case "sources":
      return <SourcesBlock block={block} />;
    case "working":
      return <WorkingBlock block={block} />;
    case "question":
      return <QuestionBlock block={block} onChoice={onChoice} />;
    case "notice":
      return <NoticeBlock block={block} />;
    case "data_notes":
      return <DataNotesBlock block={block} />;
    case "plan":
      return <PlanBlock block={block} />;
    case "finding":
      return <FindingBlock block={block} />;
    case "trace":
      return <TraceBlock block={block} />;
    default:
      return <UnknownBlock type={String((block as { type?: unknown }).type ?? "unknown")} />;
  }
}

const DETAILS = new Set(["working", "trace"]);

/** All blocks of one answer, in order; a chart takes the next Table as its twin. `workflow`: the
 *  "Agent workflow" panel, drawn above the other two detail panels (the work and the trace). */
export function BlockList({ blocks, onChoice, workflow }: { blocks: Block[]; onChoice?: (c: Choice) => void; workflow?: React.ReactNode }) {
  const used = new Set<number>();
  const items: React.ReactNode[] = [];
  // "Understood as" stays open, right after the answer's first block (its words, its notice or
  // its question), as the old page drew it; the rest of the working stays collapsed.
  const understood = blocks.find((b): b is Working => b?.type === "working")?.understood ?? [];
  const firstDetail = blocks.findIndex((b) => DETAILS.has(b?.type));
  blocks.forEach((b, i) => {
    if (used.has(i)) return;
    if (i === firstDetail && workflow) items.push(<div key="workflow" data-block="workflow">{workflow}</div>);
    let twin: Table | undefined;
    if (CHARTS.has(b?.type)) {
      const j = blocks.findIndex((x, k) => k > i && x?.type === "table" && !used.has(k));
      if (j >= 0) {
        twin = blocks[j] as Table;
        used.add(j);
      }
    }
    // a chart and its share ring sit side by side on a wide screen
    const shareAt = b?.type === "bars" || b?.type === "line" ? blocks.findIndex((x, k) => k > i && x?.type === "share" && !used.has(k)) : -1;
    if (shareAt >= 0) {
      used.add(shareAt);
      items.push(
        <div key={i} className="grid gap-4 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <div data-block={b.type} className="[&>*]:h-full">
            <BlockView block={b} twin={twin} onChoice={onChoice} />
          </div>
          <div data-block="share" className="[&>*]:h-full">
            <BlockView block={blocks[shareAt] as Share} />
          </div>
        </div>,
      );
    } else {
      items.push(
        <div key={i} data-block={typeof b?.type === "string" ? b.type : "unknown"}>
          <BlockView block={b} twin={twin} onChoice={onChoice} />
        </div>,
      );
    }
    if (i === 0 && understood.length) items.push(<UnderstoodBox key="understood" lines={understood} />);
  });
  if (firstDetail < 0 && workflow) items.push(<div key="workflow" data-block="workflow">{workflow}</div>);
  return <div className="space-y-4">{items}</div>;
}
