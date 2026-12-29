// The tower's live reads, and how often they ask. The service takes two requests a second from everybody
// together, so a followed case costs about one: its board is looked at often, all else seldom, and nothing
// is asked once the case rests.
import { useEffect, useState } from "react";
import type { UseQueryResult } from "@tanstack/react-query";
import { useAnswer } from "@/api/answer";
import type { Said } from "@/api/long";
import { getBoard, getCase, getSummary, listCases, towerKeys, type Board, type Case, type CaseList, type Step, type Summary } from "@/api/tower";

/** The board of the open case, where the agents appear one after another. */
const BOARD_MS = 1500;
/** The list before a new run has a case: then it is the only thing that is looked at. */
const FIRST_CASE_MS = 1500;
const LIST_MS = 5000;
const TILES_MS = 10_000;
/** A page that was left open asks less often after a quarter of an hour. */
const LONG_OPEN_MS = 900_000;
const SLOW_MS = 15_000;

const pace = (ms: number, looks: number) => (looks * ms < LONG_OPEN_MS ? ms : SLOW_MS);

/** A case rests when it waits for a person or is closed: then nothing changes by itself. After a yes it still
 *  stands at the wait until the second run begins, so it does not rest. */
export const atRest = (one: { status: Step; decision?: Case["decision"]; yes_kept?: boolean }): boolean => one.status === "close" || (one.status === "wait_for_person" && !one.decision && !one.yes_kept);

/** The same for a board: its row of the wait works for as long as nobody has decided. */
const boardAtRest = (board: Board): boolean => board.status === "close" || board.rows.some((row) => row.step === "wait_for_person" && row.state === "running");

/** The board went on, and the case was read before that. */
const isBehind = (one: Case, board: Board): boolean => one.status !== board.status || atRest(one) !== boardAtRest(board);

/** One case and its live board. Only the board is looked at again and again, until the case rests; the case
 *  itself is read again when its board has gone on. An empty id asks for nothing. */
export function useCaseWithBoard(id: string): { caseQuery: UseQueryResult<Said<Case>>; boardQuery: UseQueryResult<Said<Board>> } {
  const enabled = id !== "";
  const caseQuery = useAnswer(towerKeys.case(id), () => getCase(id), { enabled });
  const boardQuery = useAnswer(towerKeys.board(id), () => getBoard(id), { enabled, every: (board, looks) => !boardAtRest(board) && pace(BOARD_MS, looks) });
  const behind = !!caseQuery.data?.ok && !!boardQuery.data?.ok && isBehind(caseQuery.data.body, boardQuery.data.body);
  const { refetch } = caseQuery;
  const { dataUpdatedAt } = boardQuery;
  useEffect(() => {
    if (behind) void refetch({ cancelRefetch: false }); // a read that is on its way is enough
  }, [behind, dataUpdatedAt, refetch]);
  return { caseQuery, boardQuery };
}

/** Every case the caller may see, live while one of them runs. `expecting`: a run has begun and has no case yet. */
export const useCases = (expecting: (list: CaseList) => boolean = () => false): UseQueryResult<Said<CaseList>> =>
  useAnswer(towerKeys.cases, listCases, {
    every: (list, looks) => (expecting(list) ? FIRST_CASE_MS : list.cases.some((one) => !atRest(one)) && pace(LIST_MS, looks)),
  });

/** The numbers of today, live while `busy`. */
export const useSummary = (busy: boolean): UseQueryResult<Said<Summary>> => useAnswer(towerKeys.summary, getSummary, { every: (_now, looks) => busy && pace(TILES_MS, looks) });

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
