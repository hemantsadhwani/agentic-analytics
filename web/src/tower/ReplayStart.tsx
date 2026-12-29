// The button that starts everything: one past month of the sample data is closed again. An approver
// also gets the link that warms the system up before a demo.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { Button } from "@agentic/console-kit/button";
import { startReplay, towerKeys, warmUp, type ReplayStarted } from "@/api/tower";
import { useAuth } from "@/auth/AuthProvider";
import { ReplayMark } from "./CaseView";

/** "Run tonight's close", marked as a replay, with the service's own sentence when it says no. */
export function ReplayStart({ onStarted }: { onStarted: (run: ReplayStarted) => void }) {
  const { status, approver } = useAuth();
  const client = useQueryClient();
  const { mutate, isPending, data } = useMutation({
    mutationFn: (start: typeof warmUp) => start(),
    onSuccess: (answer) => {
      if (!answer.ok) return;
      onStarted(answer.body);
      void client.invalidateQueries({ queryKey: towerKeys.all });
    },
  });
  return (
    <section aria-label="Start a run" className="space-y-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-3">
        <Button type="button" className="h-12 px-6 text-lg" disabled={isPending} onClick={() => mutate(() => startReplay())}>
          <Play aria-hidden /> Run tonight's close
        </Button>
        <ReplayMark />
        <p className="text-ink2">Closes one past month again, as it would run at night.</p>
        {status === "in" && approver ? (
          <Button type="button" variant="link" className="ml-auto h-11" disabled={isPending} onClick={() => mutate(warmUp)}>
            Warm up before a demo
          </Button>
        ) : null}
      </div>
      {isPending ? <p role="status">Starting the watcher…</p> : null}
      {data && !data.ok ? <p role="alert" className="rounded-lg bg-wash-warn p-3">{data.message}</p> : null}
    </section>
  );
}
