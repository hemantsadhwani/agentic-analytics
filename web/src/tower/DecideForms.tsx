// The two forms behind a decision: other words for the ticket with a reason, or a no with an optional one.
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Button } from "@agentic/console-kit/button";
import { Input } from "@agentic/console-kit/input";
import type { CaseDecision, ProposedAction } from "@/api/tower";
import { REASONS, type Reason } from "@/words";

// The limits of the Python record: DRAFT_TITLE_CHARS, MAX_SENTENCES and TicketBody in workflows/tower/records.py.
const TITLE_CHARS = 110;
const BODY_CHARS = 600;
const MOST_SENTENCES = 3;

/** How many sentences a text has, counted as the record counts them. */
const sentences = (text: string) => (text.match(/[.!?](?=\s|$)/g)?.length ?? 0) + (/[.!?]$/.test(text) ? 0 : 1);

type Shared = { busy: boolean; onSend: (decision: CaseDecision) => void; onBack: () => void };

function ReasonPicker({ legend, reason, onPick }: { legend: string; reason: Reason | null; onPick: (reason: Reason) => void }) {
  const name = useId();
  return (
    <fieldset>
      <legend className="text-sm font-medium">{legend}</legend>
      <div className="mt-1 flex flex-wrap gap-1.5">
        {(Object.entries(REASONS) as [Reason, string][]).map(([code, words]) => (
          <label key={code} className="flex min-h-11 cursor-pointer items-center gap-2 rounded-full border-2 px-3 has-checked:border-primary has-checked:bg-wash-info">
            <input type="radio" name={name} value={code} checked={reason === code} onChange={() => onPick(code)} className="accent-primary" />
            {words}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

function Form({ label, send, blocked, busy, onBack, onSubmit, children }: { label: string; send: string; blocked: string | null; busy: boolean; onBack: () => void; onSubmit: () => void; children: ReactNode }) {
  const [tried, setTried] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  // The button that opened the form is gone, so the keyboard goes on from here.
  useEffect(() => {
    if (!form.current?.contains(document.activeElement)) form.current?.focus();
  }, []);
  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (blocked) setTried(true);
    else onSubmit();
  };
  return (
    <form ref={form} tabIndex={-1} aria-label={label} onSubmit={submit} className="space-y-2.5 rounded-lg border-2 border-primary/40 px-4 py-3">
      {children}
      {tried && blocked ? <p role="alert" className="text-bad">{blocked}</p> : null}
      <div className="flex flex-wrap gap-3">
        <Button type="submit" disabled={busy} className="h-11 px-5 text-base">{send}</Button>
        <Button type="button" variant="outline" disabled={busy} onClick={onBack} className="h-11 px-5 text-base">Back</Button>
      </div>
    </form>
  );
}

/** What stops an edit from being sent, or null when it can go. */
function editProblem(changed: boolean, title: string, body: string, reason: Reason | null): string | null {
  if (!title || !body) return "The title and the text cannot be empty.";
  if (sentences(body) > MOST_SENTENCES) return `The text has ${sentences(body)} sentences. At most three are allowed.`;
  if (!changed) return "Change the title or the text first, or go back and approve it as it is.";
  if (!reason) return "Pick the reason for your change.";
  return null;
}

/** Approve with other words. The reason is what the agents' next version learns from. */
export function EditForm({ action, busy, onSend, onBack }: Shared & { action: ProposedAction }) {
  const id = useId();
  const [title, setTitle] = useState(action.title);
  const [body, setBody] = useState(action.body);
  const [reason, setReason] = useState<Reason | null>(null);
  const edited = {
    edited_title: title.trim() === action.title ? null : title.trim(),
    edited_body: body.trim() === action.body ? null : body.trim(),
  };
  const blocked = editProblem(edited.edited_title !== null || edited.edited_body !== null, title.trim(), body.trim(), reason);
  return (
    <Form label="Edit the ticket" send="Approve with these changes" blocked={blocked} busy={busy} onBack={onBack} onSubmit={() => onSend({ decision: "edit", reason, ...edited })}>
      <div className="space-y-1">
        <label htmlFor={`${id}-title`} className="text-sm font-medium">Title</label>
        <Input id={`${id}-title`} autoFocus value={title} maxLength={TITLE_CHARS} onChange={(event) => setTitle(event.target.value)} className="h-10 md:text-base" />
      </div>
      <div className="space-y-1">
        <label htmlFor={`${id}-body`} className="text-sm font-medium">Text, at most three sentences</label>
        <textarea id={`${id}-body`} value={body} rows={2} maxLength={BODY_CHARS} onChange={(event) => setBody(event.target.value)} className="w-full rounded-md border border-input bg-background px-3 py-2 text-base" />
      </div>
      <ReasonPicker legend="Why did you change it?" reason={reason} onPick={setReason} />
    </Form>
  );
}

/** Say no. Nothing is sent, and the reason, if one is given, is kept as feedback. */
export function RejectForm({ busy, onSend, onBack }: Shared) {
  const [reason, setReason] = useState<Reason | null>(null);
  return (
    <Form label="Reject the ticket" send="Reject this ticket" blocked={null} busy={busy} onBack={onBack} onSubmit={() => onSend({ decision: "reject", reason })}>
      <ReasonPicker legend="What was wrong with it? (optional)" reason={reason} onPick={setReason} />
    </Form>
  );
}
