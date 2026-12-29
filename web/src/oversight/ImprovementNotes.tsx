import type { Quality } from "@/api/tower";
import { utcDate } from "@/components/time";
import { agentName } from "@/words";

/** What the improvement team proposed: one note per change, each with its pull request. */
export function ImprovementNotes({ notes }: { notes: Quality["notes"] }) {
  return (
    <ul className="divide-y rounded-xl border bg-card px-4 text-sm">
      {notes.map((note) => (
        <li key={note.id} className="space-y-1 py-3">
          <p className="text-muted-foreground">{agentName(note.agent)} · {utcDate(note.at)}</p>
          <p>{note.summary}</p>
          <a
            href={note.pull_request}
            target="_blank"
            rel="noopener noreferrer"
            className="text-primary underline underline-offset-2"
          >
            Pull request: the failing test and the fix<span className="sr-only">, for: {note.summary}</span>
          </a>
        </li>
      ))}
    </ul>
  );
}
