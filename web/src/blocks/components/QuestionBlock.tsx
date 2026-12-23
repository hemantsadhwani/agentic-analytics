import type { Choice, Question } from "@/blocks/model";
import { Button } from "@agentic/console-kit/button";

/** A clarifying question, or other ways to ask after a refusal. A choice either asks a new
 *  question or answers this one with a governed metric; the screen decides how to send it. */
export function QuestionBlock({ block, onChoice }: { block: Question; onChoice?: (c: Choice) => void }) {
  return (
    <div className="space-y-2">
      <p className="text-sm font-medium">{block.text}</p>
      {block.choices?.length ? (
        <div className="flex flex-wrap gap-2">
          {block.choices.map((c, i) => (
            <Button key={i} type="button" variant="outline" size="sm" disabled={!onChoice} onClick={() => onChoice?.(c)}>
              {c.label}
            </Button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
