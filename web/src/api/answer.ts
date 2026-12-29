// How a tower screen asks the service for something it shows. One hook, so every screen asks as the right
// person, waits when the service is busy, and does not call one lost request a dropped connection.
import { useQuery, useQueryClient, type QueryKey, type UseQueryResult } from "@tanstack/react-query";
import { useAuth } from "@/auth/AuthProvider";
import type { Said } from "./long";

/** After a 429 (too many requests in this second): the first wait, doubled each time, up to the longest. */
const FIRST_WAIT_MS = 2000;
const LONGEST_WAIT_MS = 8000;
/** So many looks in a row must fail, about two seconds apart, before the page says that the connection dropped. */
const FAILED_LOOKS = 3;
const AFTER_A_FAILED_LOOK_MS = 2000;
/** After that the page still tries this often. */
const STILL_TRYING_MS = 5000;

const pause = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/** Asks until the service has time. Nobody sees a 429: the last answer stays on screen meanwhile. */
async function askPatiently<T>(ask: () => Promise<Said<T>>, signal: AbortSignal): Promise<Said<T>> {
  let answer = await ask();
  for (let wait = FIRST_WAIT_MS; !answer.ok && answer.why === "too_many"; wait = Math.min(wait * 2, LONGEST_WAIT_MS)) {
    await pause(wait);
    if (signal.aborted) break;
    answer = await ask();
  }
  return answer;
}

type Options<T> = {
  /** when to look again, from the last answer and the number of looks so far; without it, one answer is enough */
  every?: (body: T, looks: number) => number | false;
  enabled?: boolean;
};

/** One answer of the service. It is asked only once it is known who asks: before the sign-in is read, a question
 *  would go out as a visitor's, and a person would see a visitor's answer. When looks fail, the last good answer
 *  stays (`isError` says so). */
export function useAnswer<T>(key: QueryKey, ask: () => Promise<Said<T>>, { every, enabled = true }: Options<T> = {}): UseQueryResult<Said<T>> {
  const client = useQueryClient();
  const knownWhoAsks = useAuth().status !== "loading";
  return useQuery({
    queryKey: key,
    enabled: enabled && knownWhoAsks,
    retry: FAILED_LOOKS - 1,
    retryDelay: AFTER_A_FAILED_LOOK_MS,
    queryFn: async ({ signal }) => {
      const answer = await askPatiently(ask, signal);
      const failed = !answer.ok && (answer.why === "unreachable" || client.getQueryData<Said<T>>(key)?.ok);
      if (failed) throw new Error(answer.message);
      return answer;
    },
    refetchInterval: ({ state }) => {
      const next = state.data?.ok ? (every?.(state.data.body, state.dataUpdateCount) ?? false) : false;
      return next || (state.status === "error" && STILL_TRYING_MS);
    },
  });
}
