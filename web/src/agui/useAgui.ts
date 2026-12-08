import { useCallback, useEffect, useRef, useState } from "react";
import { IDLE, runAgui, type RunRequest, type RunSnapshot } from "./run";

export type AguiRun = RunSnapshot & {
  run: (req: Omit<RunRequest, "signal">) => Promise<RunSnapshot>;
  reset: () => void;
};

/** The AG-UI stream as React state: `{steps, state, status, error}`. A new run aborts the
 *  previous one; unmounting aborts too. */
export function useAgui(): AguiRun {
  const [snap, setSnap] = useState<RunSnapshot>(IDLE);
  const ctrl = useRef<AbortController | null>(null);

  useEffect(() => () => ctrl.current?.abort(), []);

  const run = useCallback(async (req: Omit<RunRequest, "signal">) => {
    ctrl.current?.abort();
    const c = new AbortController();
    ctrl.current = c;
    return runAgui({ ...req, signal: c.signal }, (s) => {
      if (ctrl.current === c) setSnap(s);
    });
  }, []);

  const reset = useCallback(() => {
    ctrl.current?.abort();
    ctrl.current = null;
    setSnap(IDLE);
  }, []);

  return { ...snap, run, reset };
}
