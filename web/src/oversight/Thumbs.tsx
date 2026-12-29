import { useState } from "react";
import { ThumbsDown, ThumbsUp } from "lucide-react";
import { Button } from "@agentic/console-kit/button";
import { giveThumb, type Thumb } from "@/api/tower";

const CHOICES = [
  { signal: "thumb_up", name: "Helpful", said: "Thank you. You said: helpful.", Icon: ThumbsUp },
  { signal: "thumb_down", name: "Not helpful", said: "Thank you. You said: not helpful.", Icon: ThumbsDown },
] as const;

const SUBJECT = { case: "finding", answer: "answer" } as const;

/** A thumb up or down on one answer or case: one press, and a second press on the other one changes it.
 *  `subject.id` is the id the service gave. Give the component that id as its `key` too. */
export function Thumbs({ subject }: { subject: Thumb["subject"] }) {
  const [given, setGiven] = useState<Thumb["signal"] | null>(null);
  const [note, setNote] = useState("");

  async function give(signal: Thumb["signal"], said: string) {
    if (signal === given) return;
    const before = given;
    setGiven(signal);
    setNote("");
    const kept = await giveThumb({ signal, subject });
    setNote(kept.ok ? said : kept.message);
    if (!kept.ok) setGiven(before);
  }

  return (
    <div className="flex flex-wrap items-center gap-2 text-sm">
      <div role="group" aria-label={`Was this ${SUBJECT[subject.kind]} helpful?`} className="flex items-center gap-2">
        <span aria-hidden className="text-muted-foreground">Was this {SUBJECT[subject.kind]} helpful?</span>
        {CHOICES.map(({ signal, name, said, Icon }) => (
          <Button
            key={signal}
            type="button"
            variant={given === signal ? "default" : "outline"}
            className="size-11"
            aria-label={name}
            title={name}
            aria-pressed={given === signal}
            onClick={() => void give(signal, said)}
          >
            <Icon aria-hidden />
          </Button>
        ))}
      </div>
      <p role="status" className="text-muted-foreground">{note}</p>
    </div>
  );
}
