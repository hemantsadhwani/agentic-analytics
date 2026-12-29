// The one drawing of the system: what happens, in order, and who does it. It lights up the part the
// open case is in. Wide screens get a row, narrow ones a column; both draw the same parts.
import { cn } from "@agentic/console-kit/cn";
import { PARTS, watching, type Part, type PartName, type PartState } from "./parts";
import { FitText } from "./FitText";
import { shortName } from "./Who";

type States = Record<PartName, PartState>;
type At = { part: Part; state: PartState; x: number; y: number };

/** The protocol on the line into a part, where the work leaves this team's own process. */
const PROTOCOL: Partial<Record<PartName, string>> = { demand: "A2A", ticket: "MCP" };

const BOX: Record<PartState, string> = {
  idle: "fill-card stroke-input",
  now: "fill-wash-info stroke-primary",
  done: "fill-card stroke-good",
  skipped: "fill-muted stroke-input",
  failed: "fill-wash-bad stroke-bad",
};
const STATE_WORD: Record<PartState, string> = { idle: "", now: "● now", done: "✓ done", skipped: "skipped", failed: "✕ failed" };
const WORD_CLS: Record<PartState, string> = { idle: "", now: "fill-primary", done: "fill-good", skipped: "fill-muted-foreground", failed: "fill-bad" };

function Frame({ state, x, y, width, height }: { state: PartState; x: number; y: number; width: number; height: number }) {
  return <rect x={x} y={y} width={width} height={height} rx={12} strokeWidth={state === "now" ? 3.5 : 1.5} strokeDasharray={state === "skipped" ? "5 4" : undefined} className={BOX[state]} />;
}

// --- a row: seven boxes, 126 wide, 37 apart -----------------------------------------------------------

const WIDE = { width: 126, height: 98, gap: 37, top: 26 };
const ROOM = WIDE.width - 8;

function WideBox({ part, state, x, y }: At) {
  const middle = x + WIDE.width / 2;
  return (
    <g textAnchor="middle">
      <text x={middle} y={y + WIDE.height + 17} fontSize={14} fontWeight={700} className={WORD_CLS[state]}>{STATE_WORD[state]}</text>
      <Frame state={state} x={x} y={y} width={WIDE.width} height={WIDE.height} />
      <FitText room={ROOM} x={middle} y={y + 25} fontSize={17} fontWeight={700} className="fill-foreground">{part.title}</FitText>
      <FitText room={ROOM} x={middle} y={y + 43} fontSize={12} fontWeight={600} className="fill-accent-foreground">{shortName(part.who)}</FitText>
      {part.does.map((line, i) => (
        <FitText key={line} room={ROOM} x={middle} y={y + 66 + i * 18} fontSize={13.5} className="fill-ink2">{line}</FitText>
      ))}
    </g>
  );
}

function WideArrow({ part, state, x, y }: At) {
  const middle = y + WIDE.height / 2;
  const reached = state === "now" || state === "done";
  return (
    <g>
      <path d={`M${x - WIDE.gap + 4} ${middle}H${x - 6}m-6 -5l6 5l-6 5`} fill="none" strokeWidth={2} className={reached ? "stroke-primary" : "stroke-muted-foreground"} />
      <FitText room={WIDE.gap - 9} x={x - WIDE.gap / 2 - 3} y={middle - 12} fontSize={12} fontWeight={700} textAnchor="middle" className="fill-primary">{PROTOCOL[part.name]}</FitText>
    </g>
  );
}

/** The dashed frame around the one part that another team owns. */
function OtherTeam({ x }: { x: number }) {
  return (
    <g>
      <rect x={x - 6} y={2} width={WIDE.width + 12} height={WIDE.height + 47} rx={16} strokeWidth={2} strokeDasharray="7 5" className="fill-none stroke-warning" />
      <FitText room={ROOM} x={x + WIDE.width / 2} y={18} fontSize={13} fontWeight={700} textAnchor="middle" className="fill-warning">The forecast team</FitText>
    </g>
  );
}

function Wide({ states }: { states: States }) {
  const boxes = PARTS.map((part, i) => ({ part, state: states[part.name], x: 2 + i * (WIDE.width + WIDE.gap), y: WIDE.top }));
  return (
    <svg viewBox="0 0 1108 150" aria-hidden className="hidden w-full lg:block">
      {boxes.filter((box) => box.part.who === "other").map((box) => <OtherTeam key={box.part.name} x={box.x} />)}
      {boxes.slice(1).map((box) => <WideArrow key={box.part.name} {...box} />)}
      {boxes.map((box) => <WideBox key={box.part.name} {...box} />)}
    </svg>
  );
}

// --- a column, for a phone -----------------------------------------------------------------------------

const TALL = { width: 336, height: 62, step: 86 };

function TallBox({ part, state, x, y }: At) {
  const protocol = PROTOCOL[part.name];
  return (
    <g>
      {y > 2 ? <path d={`M30 ${y - 22}V${y - 4}m-5 -6l5 6l5 -6`} fill="none" strokeWidth={2} className="stroke-muted-foreground" /> : null}
      {protocol ? <text x={42} y={y - 8} fontSize={12} fontWeight={700} className="fill-primary">{protocol}</text> : null}
      <Frame state={state} x={x} y={y} width={TALL.width} height={TALL.height} />
      <FitText room={114} x={14} y={y + 25} fontSize={16} fontWeight={700} className="fill-foreground">{part.title}</FitText>
      <FitText room={136} x={134} y={y + 25} fontSize={12.5} fontWeight={600} className="fill-accent-foreground">{shortName(part.who)}</FitText>
      <text x={TALL.width - 10} y={y + 25} fontSize={12.5} fontWeight={700} textAnchor="end" className={WORD_CLS[state]}>{STATE_WORD[state]}</text>
      <FitText room={TALL.width - 28} x={14} y={y + 47} fontSize={13} className="fill-ink2">{part.does.join(" ")}</FitText>
    </g>
  );
}

function Tall({ states }: { states: States }) {
  return (
    <svg viewBox={`0 0 340 ${PARTS.length * TALL.step}`} aria-hidden className="mx-auto w-full max-w-md lg:hidden">
      {PARTS.map((part, i) => <TallBox key={part.name} part={part} state={states[part.name]} x={2} y={2 + i * TALL.step} />)}
    </svg>
  );
}

/** The drawing in words, for a person who cannot see it. */
function inWords(states: States): string {
  const steps = PARTS.map((part) => `${part.title}, by ${shortName(part.who)}`).join("; then ");
  const now = PARTS.find((part) => states[part.name] === "now");
  return `How the work goes: ${steps}. ${now ? `The work is at ${now.title} now.` : "Nothing is at work now."}`;
}

/** The system in one picture. `states` lights up where the open case is; without it nothing is lit. */
export function Drawing({ states = watching(false), className }: { states?: States; className?: string }) {
  return (
    <figure role="img" aria-label={inWords(states)} className={cn("rounded-2xl border bg-card px-4 py-2 shadow-sm", className)}>
      <Wide states={states} />
      <Tall states={states} />
    </figure>
  );
}
