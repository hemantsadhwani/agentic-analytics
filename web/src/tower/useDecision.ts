// Sending a person's decision about a case, and who may do that.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { towerKeys, type Case } from "@/api/tower";
import type { Said } from "@/api/long";
import type { Auth } from "@/auth/AuthProvider";

/** Why this person cannot decide, or null when they can. */
export function whyNot(auth: Pick<Auth, "status" | "approver">, replay: boolean): string | null {
  if (auth.status === "in" && auth.approver) return null;
  if (auth.status === "in") return "Your account is not an approver, so you cannot decide this.";
  return replay
    ? "Only a signed-in approver can decide. You started this replay as a visitor, so it can never open a ticket."
    : "Only a signed-in approver can decide. Sign in at the top of the page.";
}

/** Sends one call about the case. The answer is the case as it is now, so the page shows it at once. */
export function useDecision(id: string) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: (send: () => Promise<Said<Case>>) => send(),
    onSuccess: async (answer) => {
      if (answer.ok) client.setQueryData(towerKeys.case(id), answer);
      await Promise.all([client.invalidateQueries({ queryKey: towerKeys.all }), client.invalidateQueries({ queryKey: towerKeys.quality })]);
    },
  });
}
