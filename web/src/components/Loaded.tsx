import type { ReactNode } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import type { Said } from "@/api/long";

type Props<T> = {
  query: UseQueryResult<Said<T>>;
  /** what is loading, in words: "the cases" */
  what: string;
  /** the sentence for an empty answer, or null when there is something to show */
  empty?: (body: T) => string | null;
  children: (body: T) => ReactNode;
};

/** One service answer in its four states: loading, refused (in the service's own words), empty, filled.
 *  When a later look fails, the last good answer stays. */
export function Loaded<T>({ query, what, empty, children }: Props<T>) {
  const answer = query.data;
  if (query.isError && !answer) return <p role="alert" className="text-sm">The service could not be reached just now.</p>;
  if (!answer) return <p role="status" className="text-sm text-muted-foreground">Loading {what}…</p>;
  if (!answer.ok) return <p role="alert" className="text-sm">{answer.message}</p>;
  const nothing = empty?.(answer.body);
  if (nothing) return <p className="text-sm text-muted-foreground">{nothing}</p>;
  return <>{children(answer.body)}</>;
}
