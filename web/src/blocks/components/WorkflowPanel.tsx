import { ChevronRight } from "lucide-react";
import type { Step, SubAgent } from "@/agui/run";
import type { Trace } from "@/blocks/model";
import { stepDoers, workflowSummary } from "@/blocks/workflow";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@agentic/console-kit/collapsible";
import { StepTree } from "./StepTree";

/** "Agent workflow": every step of a finished answer and who did it. Collapsed. "Show the work"
 *  holds the query and the checks; "Trace" holds the time and the cost. */
export function WorkflowPanel({ steps, agents, trace }: { steps: Step[]; agents: SubAgent[]; trace?: Trace }) {
  return (
    <Collapsible className="rounded-lg border bg-card">
      <CollapsibleTrigger className="group flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm font-semibold hover:bg-muted">
        <ChevronRight aria-hidden className="size-4 transition-transform group-data-[state=open]:rotate-90" />
        {workflowSummary(steps, trace)}
      </CollapsibleTrigger>
      <CollapsibleContent className="border-t px-3 py-3">
        <StepTree steps={steps} agents={agents} doers={stepDoers(steps, trace)} />
      </CollapsibleContent>
    </Collapsible>
  );
}
