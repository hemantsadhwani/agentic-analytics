// The tower's live reads. A case is read about once a second while it runs, and not at all once it rests.
import { useEffect, useState } from "react";
import { useQuery, useQueryClient, type QueryKey, type UseQueryResult } from "@tanstack/react-query";
import { getBoard, getCase, listCases, towerKeys, type Board, type Case, type CaseList, type Step } from "@/api/tower";
import type { Said } from "@/api/long";

const LIVE_MS = 1000;
/** After so many looks (a quarter of an hour) an open page asks less often. */
const MANY_LOOKS = 900;
const SLOW_MS = 15_000;

/** A case rests when it waits for a person or is closed: then nothing changes by itself. After a yes it still
 *  stands at the wait until the second run begins, so it does not rest. */
export const atRest = (one: { status: Step; decision?: Case["decision"]; yes_kept?: boolean }): boolean => one.status === "close" || (one.status === "wait_for_person" && !one.decision && !one.yes_kept);

/** The same for a board: its row of the wait works for as long as nobody has decided. */
const boardAtRest = (board: Board): boolean => board.status === "close" || board.rows.some((row) => row.step === "wait_for_person" && row.state === "running");

const pace = (looks: number) => (looks < MANY_LOOKS ? LIVE_MS : SLOW_MS);

/** Reads again while `moving`. If one look fails, the last good answer stays on screen (`isError` says so). */
function useLive<T>(key: QueryKey, ask: () => Promise<Said<T>>, moving: (body: T) => boolean, enabled = true): UseQueryResult<Said<T>> {
  const client = useQueryClient();
  return useQuery({
    queryKey: key,
    enabled,
    retry: false,
    queryFn: async () => {
      const answer = await ask();
      if (!answer.ok && client.getQueryData<Said<T>>(key)?.ok) throw new Error(answer.message);
      return answer;
    },
    refetchInterval: ({ state }) => {
      const works = state.status === "error" || (state.data?.ok === true && moving(state.data.body));
      return works && pace(state.dataUpdateCount);
    },
  });
}

/** One whole case, live until it rests. An empty id asks for nothing. */
export const useCase = (id: string): UseQueryResult<Said<Case>> => useLive(towerKeys.case(id), () => getCase(id), (one) => !atRest(one), id !== "");

/** The board of one case, live until the case rests. An empty id asks for nothing. */
export const useBoard = (id: string): UseQueryResult<Said<Board>> => useLive(towerKeys.board(id), () => getBoard(id), (board) => !boardAtRest(board), id !== "");

/** Every case the caller may see. `watching`: keep looking, also while no case runs yet. */
export const useCases = (watching = false): UseQueryResult<Said<CaseList>> =>
  useLive(towerKeys.cases, listCases, (list) => watching || list.cases.some((one) => !atRest(one)));

/** The time now, once a second while `on`. */
export function useClock(on: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!on) return;
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [on]);
  return now;
}
