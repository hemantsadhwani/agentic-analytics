import { Fragment } from "react";
import type { Quality } from "@/api/tower";
import { FilePath } from "@/components/FilePath";
import { utcDate } from "@/components/time";
import { agentName } from "@/words";

type Note = Quality["notes"][number];

/** What was wrong, the test that failed because of it, and the fix. A note may have only the first. */
function Change({ found, failing_test, fix }: Note) {
  const parts = [["Found", found], ["Failing test", failing_test], ["Fix", fix]] as const;
  return (
    <dl className="grid gap-x-3 gap-y-1 sm:grid-cols-[7rem_1fr]">
      {parts.map(([name, words]) => words ? (
        <Fragment key={name}>
          <dt className="text-muted-foreground">{name}</dt>
          <dd>{words}</dd>
        </Fragment>
      ) : null)}
    </dl>
  );
}

/** What the improvement team proposed: one note per change, with the way to its pull request if it has one. */
export function ImprovementNotes({ notes }: { notes: Quality["notes"] }) {
  return (
    <ul className="divide-y rounded-xl border bg-card px-4 text-sm">
      {notes.map((note) => (
        <li key={note.id} className="space-y-1 py-3">
          <p className="text-muted-foreground">{agentName(note.agent)} · {utcDate(note.at)}</p>
          <Change {...note} />
          {note.file ? <p className="text-xs text-muted-foreground">In <FilePath path={note.file} /></p> : null}
          {note.pull_request ? (
            <a href={note.pull_request} target="_blank" rel="noopener noreferrer" className="text-primary underline underline-offset-2">
              Find its pull request<span className="sr-only">, for: {note.found} (new tab)</span>
            </a>
          ) : <p className="text-muted-foreground">No pull request yet.</p>}
        </li>
      ))}
    </ul>
  );
}
