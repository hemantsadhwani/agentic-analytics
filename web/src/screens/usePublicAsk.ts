import { useCallback, useEffect, useRef, useState } from "react";
import { useSearchParams } from "react-router";
import { useQueryClient } from "@tanstack/react-query";
import { compatState } from "@/agui/compat";
import { makeRunInput } from "@/agui/run";
import { useAgui } from "@/agui/useAgui";
import { keys } from "@/api/queries";
import type { Choice } from "@/blocks/model";

export const MAX_Q = 300;

/** The public question box's mechanics, shared by Ask and Investigate: one run over
 *  `/api/agui` (live progress opted in by run.ts), the old `/api/ask` as the fallback, the
 *  health line refreshed after each answer, `?q=` asked once per address, and a clarify
 *  choice asked as the rephrased question or the same question with the chosen metric. */
export function usePublicAsk() {
  const [params] = useSearchParams();
  const [text, setText] = useState("");
  const [asked, setAsked] = useState("");
  const run = useAgui();
  const qc = useQueryClient();
  const { run: start } = run;

  const ask = useCallback(
    async (question: string, metric?: string) => {
      setAsked(question);
      const forwarded: Record<string, string> = metric ? { metric } : {};
      await start({
        endpoint: "/api/agui",
        fallback: "/api/ask",
        input: makeRunInput(question, forwarded),
        fallbackBody: metric ? { question, metric } : { question },
        adapt: (b) => ({ state: compatState(b) }),
      });
      void qc.invalidateQueries({ queryKey: keys.health });
    },
    [start, qc],
  );

  // ?q=<question> fills the box and asks (once per address).
  const preset = params.get("q");
  const done = useRef<string | null>(null);
  useEffect(() => {
    if (preset && preset.length <= MAX_Q && done.current !== preset) {
      done.current = preset;
      setText(preset);
      void ask(preset);
    }
  }, [preset, ask]);

  const onChoice = (c: Choice) => {
    if (c.question) {
      setText(c.question);
      void ask(c.question);
    } else if (c.metric) {
      void ask(asked, c.metric);
    }
  };

  return { run, text, setText, asked, ask, onChoice, busy: run.status === "running" };
}
