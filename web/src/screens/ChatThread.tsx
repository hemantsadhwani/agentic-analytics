// The conversation, drawn by assistant-ui on an external-store runtime: our own list of turns
// is the store; assistant-ui gives the thread structure (roles, viewport, auto-scroll).
// The assistant's content is NOT assistant-ui's text: each assistant turn looks up our own
// item and draws its blocks with our components (or, for a past turn, its stored text).
import { createContext, useContext } from "react";
import { AssistantRuntimeProvider, ThreadPrimitive, useAuiState, useExternalStoreRuntime } from "@assistant-ui/react";
import type { RunSnapshot } from "@/agui/run";
import { AnswerView } from "@/blocks/AnswerView";
import { STATUS, TONE } from "@/blocks/labels";
import type { Choice } from "@/blocks/model";
import { StatusPill } from "@agentic/console-kit/status-pill";
import { ContinueLong } from "./long/ContinueLong";

export type ChatItem = {
  id: string;
  role: "user" | "assistant";
  text: string;
  /** user turns: the follow-up rewritten as one full question */
  readAs?: string | null;
  /** past assistant turns (history keeps text only) */
  status?: string;
  /** assistant turns answered in this session: the run, with its blocks */
  snap?: RunSnapshot;
};

type Ctx = { byId: Map<string, ChatItem>; onChoice?: (c: Choice) => void };
const Items = createContext<Ctx>({ byId: new Map() });

function useItem(): ChatItem | undefined {
  const id = useAuiState((s) => s.message.id);
  return useContext(Items).byId.get(id);
}

function UserTurn() {
  const it = useItem();
  if (!it) return null;
  return (
    <div className="flex flex-col items-end gap-1">
      <p className="max-w-[85%] rounded-2xl rounded-br-sm bg-primary px-3.5 py-2 text-sm text-primary-foreground">{it.text}</p>
      {it.readAs && it.readAs !== it.text ? <p className="text-xs text-muted-foreground">Read as: {it.readAs}</p> : null}
    </div>
  );
}

function AssistantTurn() {
  const it = useItem();
  const { onChoice } = useContext(Items);
  if (!it) return null;
  if (it.snap) {
    return (
      <div className="max-w-full">
        <AnswerView run={it.snap} question="" onChoice={onChoice} />
        <ContinueLong run={it.snap} />
      </div>
    );
  }
  return (
    <div className="max-w-[85%] space-y-1 rounded-2xl rounded-bl-sm border bg-card px-3.5 py-2">
      <StatusPill tone={TONE[it.status ?? ""] ?? "neutral"}>{STATUS[it.status ?? ""] ?? it.status}</StatusPill>
      <p className="text-sm">{it.text}</p>
    </div>
  );
}

export function ChatThread({ items, running, onChoice }: { items: ChatItem[]; running: boolean; onChoice?: (c: Choice) => void }) {
  const runtime = useExternalStoreRuntime<ChatItem>({
    messages: items,
    isRunning: running,
    convertMessage: (m) => ({ id: m.id, role: m.role, content: m.text || " " }),
    onNew: async () => {
      /* turns are sent by our own form (it also takes the suggestion chips); not by assistant-ui's composer */
    },
  });
  const byId = new Map(items.map((i) => [i.id, i]));
  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <Items.Provider value={{ byId, onChoice }}>
        <ThreadPrimitive.Root className="flex flex-col">
          <ThreadPrimitive.Viewport className="flex max-h-[70vh] flex-col gap-4 overflow-y-auto py-2" aria-label="Conversation">
            <ThreadPrimitive.Messages components={{ UserMessage: UserTurn, AssistantMessage: AssistantTurn }} />
          </ThreadPrimitive.Viewport>
        </ThreadPrimitive.Root>
      </Items.Provider>
    </AssistantRuntimeProvider>
  );
}
