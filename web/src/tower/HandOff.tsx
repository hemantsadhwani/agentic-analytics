// The work leaves this team: the forecast team's own agent is asked over A2A, and its verdict comes back.
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp } from "lucide-react";
import type { NodeState } from "@agentic/console-kit/run-node";
import { cn } from "@agentic/console-kit/cn";
import type { Board, Case, Review } from "@/api/tower";
import { Section } from "./Section";
import { currentStep, stageOf } from "./stages";
import { VERDICTS } from "./words";

const asked = (state: NodeState) => state !== "idle" && state !== "unused";

/** One message on its way over the boundary. The arrow points across on a wide screen, down or up on a phone. */
function Message({ way, on, children }: { way: "there" | "back"; on: boolean; children: string }) {
  const [Across, Along] = way === "there" ? [ArrowRight, ArrowDown] : [ArrowLeft, ArrowUp];
  return (
    <p className={cn("flex items-center justify-center gap-2 rounded-full border-2 bg-card px-3 py-1 text-sm font-semibold", on ? "border-primary text-foreground" : "border-dashed text-muted-foreground", way === "back" && "sm:flex-row-reverse")}>
      {children}
      <Across aria-hidden className="hidden size-5 shrink-0 sm:block" />
      <Along aria-hidden className="size-5 shrink-0 sm:hidden" />
    </p>
  );
}

function Side({ owner, name, className, children }: { owner: string; name: string; className: string; children: React.ReactNode }) {
  return (
    <div role="group" aria-label={owner} className={cn("space-y-2 rounded-lg border-2 px-4 py-3", className)}>
      <p className="text-sm font-semibold text-ink2">{owner}</p>
      <p className="font-semibold">{name}</p>
      {children}
    </div>
  );
}

function Verdict({ review }: { review: Review }) {
  const { text, meaning } = VERDICTS[review.verdict];
  return (
    <div className="space-y-1">
      <p className="text-lg font-semibold">“{text}”</p>
      <p className="text-ink2">{meaning}</p>
    </div>
  );
}

const WAITS: Partial<Record<NodeState, string>> = {
  idle: "Asked when the finding is ready.",
  active: "It is testing the forecast again on its own data.",
  failed: "It gave no verdict.",
};

/** The verdict in one line. What it means stays readable while the ticket is being written. */
function resultOf(one: Case): string {
  if (!one.review) return "";
  const { text, meaning } = VERDICTS[one.review.verdict];
  return one.status === "propose" || one.status === "rules" ? `${text}. ${meaning}` : text;
}

/** The boundary between two teams, the request that crosses it and the verdict that returns. */
export function HandOff({ one, board }: { one: Case; board: Board | null }) {
  const stage = stageOf(one, board, "review");
  if (!one.review && (one.closed_as || stage.state === "unused")) return null;
  return (
    <Section title="Forecast team's agent" who={["other"]} {...stage} current={currentStep(one) === "review"} result={resultOf(one)}>
      <div className="grid items-stretch gap-3 sm:grid-cols-[1fr_auto_1.2fr]">
        <Side owner="This team" name="Sales Control Tower" className="border-primary/40">
          <p className="text-ink2">Asks: is the forecast behind this case still good?</p>
        </Side>
        <div className="relative flex flex-col justify-center gap-3 sm:px-3">
          <span aria-hidden className="absolute inset-y-0 left-1/2 hidden border-l-2 border-dashed border-warning sm:block" />
          <div className="relative space-y-3">
            <Message way="there" on={asked(stage.state)}>request (A2A)</Message>
            <Message way="back" on={one.review !== null}>verdict</Message>
          </div>
        </div>
        <Side owner="The forecast team" name="Demand agent: its own data, its own deployment" className="border-dashed border-warning">
          {one.review ? <Verdict review={one.review} /> : <p className="text-ink2">{WAITS[stage.state]}</p>}
        </Side>
      </div>
    </Section>
  );
}
