import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Lock, MessageCircle } from "lucide-react";
import { currentToken, expireSession } from "@/api/client";
import { keys, useMemory, useThread, useThreads } from "@/api/queries";
import { compatTurnState } from "@/agui/compat";
import { makeRunInput, runAgui, IDLE, type RunSnapshot } from "@/agui/run";
import type { Choice } from "@/blocks/model";
import { Button } from "@agentic/console-kit/button";
import { cn } from "@agentic/console-kit/cn";
import { ChatThread, type ChatItem } from "./ChatThread";
import { MAX_Q } from "./Ask";
import { InvestigateChips } from "./investigate/examples";
import { SignedInOnly, WorkspaceHeader } from "./Workspace";

const STARTERS = [
  { q: "What were internet sales in Canada in 2013?", tag: "Start", text: "Internet sales in Canada in 2013" },
  { q: "and France?", tag: "Follow-up", text: "and France?" },
  { q: "What is the forecast for Bikes in Canada next quarter?", tag: "Forecast", text: "Bikes in Canada, next quarter" },
];
const MEMORY_CHIPS = [
  { q: "remember that MB38 means Mountain-200 Black, 38", text: "Remember a term" },
  { q: "set my default to Canada", text: "Set a default" },
  { q: "what do you remember?", text: "What do you remember?" },
  { q: "forget everything", text: "Forget everything" },
];

const norm = (s: string) => s.trim().replace(/\s+/g, " ").toLowerCase();
let seq = 0;
const nid = (p: string) => `${p}-${Date.now()}-${seq++}`;

export function Chat() {
  return (
    <SignedInOnly what="Your chat">
      <WorkspaceHeader />
      <ChatPanels />
    </SignedInOnly>
  );
}

function ChatPanels() {
  const qc = useQueryClient();
  const threads = useThreads(true);
  const memory = useMemory(true);
  const [opened, setOpened] = useState<string | null>(null); // the thread whose history is shown
  const [thread, setThread] = useState<string | null>(null); // the thread the next turn continues
  const history = useThread(opened);
  const [live, setLive] = useState<ChatItem[]>([]);
  const [text, setText] = useState("");
  const [running, setRunning] = useState(false);
  const box = useRef<HTMLInputElement>(null);
  const ctrl = useRef<AbortController | null>(null);
  useEffect(() => () => ctrl.current?.abort(), []);

  const past: ChatItem[] =
    opened && history.data?.ok
      ? history.data.turns.flatMap((t, i) => [
          { id: `h${i}u`, role: "user" as const, text: t.message, readAs: t.standalone || null },
          { id: `h${i}a`, role: "assistant" as const, text: t.text, status: t.status },
        ])
      : [];
  const items = [...past, ...live];
  const title = opened && history.data?.ok ? `Thread: ${history.data.title}` : thread ? "This thread" : "New thread";

  async function send(message: string) {
    ctrl.current?.abort();
    const c = new AbortController();
    ctrl.current = c;
    const uid = nid("u");
    const aid = nid("a");
    setLive((l) => [...l, { id: uid, role: "user", text: message }, { id: aid, role: "assistant", text: "", snap: { ...IDLE, status: "running" } }]);
    setRunning(true);
    const update = (snap: RunSnapshot, readAs?: string | null) =>
      setLive((l) => l.map((it) => (it.id === aid ? { ...it, snap } : it.id === uid && readAs !== undefined ? { ...it, readAs } : it)));
    const forwarded: Record<string, string> = thread ? { thread } : {};
    const final = await runAgui(
      {
        endpoint: "/api/me/agui",
        fallback: "/api/me/ask",
        input: makeRunInput(message, forwarded),
        fallbackBody: thread ? { message, thread } : { message },
        adapt: (b) => compatTurnState(b),
        headers: (): Record<string, string> => {
          const t = currentToken();
          return t ? { authorization: `Bearer ${t}` } : {};
        },
        onUnauthorized: () => expireSession("Please sign in again."),
        signal: c.signal,
      },
      (s) => update(s),
    );
    if (ctrl.current !== c) return;
    setRunning(false);
    // "Read as": the compatibility route says it; on AG-UI the snapshot's question is the
    // question the service answered, shown when it differs from what was typed.
    const readAs = final.readAs ?? (final.state && norm(final.state.question) !== norm(message) ? final.state.question : null);
    update(final, readAs);
    if (final.state?.thread) setThread(final.state.thread);
    void qc.invalidateQueries({ queryKey: keys.threads });
    void qc.invalidateQueries({ queryKey: keys.memory });
  }

  function onChoice(c: Choice) {
    // A question choice is asked as is; a metric choice is answered by its label, which the
    // follow-up reader matches to the option (agentic_reporting/agents/sales_chat/followup.py pick_option).
    void send(c.question ?? c.label);
  }

  function openThread(id: string) {
    ctrl.current?.abort();
    setRunning(false);
    setOpened(id);
    setThread(id);
    setLive([]);
    void qc.invalidateQueries({ queryKey: keys.thread(id) });
  }

  function newThread() {
    ctrl.current?.abort();
    setRunning(false);
    setOpened(null);
    setThread(null);
    setLive([]);
  }

  const fill = (q: string) => {
    setText(q);
    box.current?.focus();
  };

  return (
    <div className="mx-auto grid max-w-6xl gap-6 px-6 py-8">
      <section aria-labelledby="chat-h" className="rounded-2xl border bg-card p-5">
        <h2 id="chat-h" className="flex items-center gap-2 text-xl font-bold">
          <MessageCircle aria-hidden className="size-5 text-primary" /> Your chat
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Your threads are yours alone. A follow-up such as "and France?" is rewritten into one full question and shown to you as "Read as". Saved terms and your default scope work the same way.
        </p>
        <div className="mt-4 grid gap-6 md:grid-cols-[240px_1fr]">
          <div>
            <div className="mb-2 flex items-center justify-between">
              <b>Threads</b>
              <Button type="button" size="sm" variant="outline" onClick={newThread}>
                New thread
              </Button>
            </div>
            <ul className="space-y-1">
              {(threads.data ?? []).map((t) => (
                <li key={t.id}>
                  <button
                    type="button"
                    onClick={() => openThread(t.id)}
                    aria-current={t.id === opened ? "true" : undefined}
                    className={cn("w-full rounded-md px-2 py-1 text-left text-sm hover:bg-muted", t.id === opened && "bg-accent text-accent-foreground")}
                  >
                    {t.title} · {t.turns} {t.turns === 1 ? "turn" : "turns"}
                  </button>
                </li>
              ))}
              {threads.data && !threads.data.length ? <li className="text-sm text-muted-foreground">No threads yet.</li> : null}
            </ul>
          </div>
          <div className="min-w-0">
            <p className="mb-2 text-sm font-semibold text-muted-foreground">{title}</p>
            <ChatThread items={items} running={running} onChoice={onChoice} />
            {!items.length ? (
              <div className="mb-3 flex flex-wrap items-center gap-2">
                <span className="text-xs font-semibold tracking-wider text-muted-foreground uppercase">Try</span>
                {STARTERS.map((s) => (
                  <button
                    key={s.q}
                    type="button"
                    onClick={() => fill(s.q)}
                    className="inline-flex items-center gap-2 rounded-full border bg-card py-1 pr-3 pl-1 text-[13.5px] font-medium hover:border-ring"
                  >
                    <span className="rounded-full bg-accent px-2 py-0.5 text-[11px] font-semibold text-accent-foreground">{s.tag}</span>
                    {s.text}
                  </button>
                ))}
                <InvestigateChips onPick={fill} className="flex w-full flex-wrap items-center gap-2" />
              </div>
            ) : null}
            <form
              className="flex gap-2"
              autoComplete="off"
              onSubmit={(e) => {
                e.preventDefault();
                const q = text.trim();
                if (q) {
                  setText("");
                  void send(q);
                }
              }}
            >
              <label htmlFor="me-q" className="sr-only">
                Your question
              </label>
              <input
                id="me-q"
                ref={box}
                type="text"
                maxLength={MAX_Q}
                required
                value={text}
                onChange={(e) => setText(e.target.value)}
                placeholder='e.g. Internet sales in Canada in 2013? Then: "and France?"'
                className="min-w-0 flex-1 rounded-lg border bg-background px-3.5 py-2.5 placeholder:text-muted-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
              />
              <Button type="submit" disabled={running}>
                Ask <ArrowRight aria-hidden />
              </Button>
            </form>
          </div>
        </div>
      </section>

      <section aria-labelledby="mem-h" className="rounded-2xl border bg-card p-5">
        <h2 id="mem-h" className="flex items-center gap-2 text-xl font-bold">
          <Lock aria-hidden className="size-5 text-primary" /> My memory
        </h2>
        <p className="mt-1 text-sm text-muted-foreground">
          Only what you asked it to keep. In your chat, say "remember that MB38 means Mountain-200 Black, 38", "set my default to Canada", "what do you remember?" or "forget everything".
        </p>
        <pre className="mt-3 min-h-10 rounded-md bg-code p-3 font-mono text-sm whitespace-pre-wrap" data-testid="memory">
          {memory.data ?? ""}
        </pre>
        <div className="mt-3 flex flex-wrap gap-2">
          {MEMORY_CHIPS.map((m) => (
            <Button key={m.q} type="button" size="sm" variant="outline" onClick={() => fill(m.q)}>
              {m.text}
            </Button>
          ))}
        </div>
        <p className="mt-2 text-xs text-muted-foreground">A click only fills your chat box. Nothing is sent until you press Ask.</p>
      </section>
    </div>
  );
}
