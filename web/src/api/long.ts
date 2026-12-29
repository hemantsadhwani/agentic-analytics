// Long investigations and past cases (ADR-0049) over the typed client. The types come from
// openapi.json (`npm run gen`); the service builds every field by code
// (agentic_reporting/agents/investigation/long/views.py).
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, TOO_MANY_CODE } from "./client";
import { POLL_MS } from "./queries";
import type { components } from "./schema";

export type LongJob = components["schemas"]["LongJob"];
export type LongJobs = components["schemas"]["LongJobs"];
export type PastCase = components["schemas"]["PastCase"];
export type Option = { label?: string; metric?: string; rephrase?: string };
/** Why there is no answer: the service said no, it had no time for one more request, or it could not be reached. */
type Why = "refused" | "too_many" | "unreachable";
export type Said<T> = { ok: true; body: T } | { ok: false; why: Why; message: string; options: Option[]; job: string | null };

export const longKeys = {
  all: ["me", "long"] as const,
  job: (id: string) => ["me", "long", id] as const,
  cases: ["me", "cases"] as const,
  case: (id: string) => ["me", "cases", id] as const,
};

const UNREACHABLE = "The service could not be reached just now.";

type Reply<T> = { data?: T; error?: unknown; response: Response };

/** Every refusal of the service has a code. An answer without one comes from something in front of it. */
function whyNot(code: unknown): Why {
  if (code === TOO_MANY_CODE) return "too_many";
  return typeof code === "string" ? "refused" : "unreachable";
}

/** The body, or the service's own words for its refusal. */
export async function said<T>(call: () => Promise<Reply<T>>): Promise<Said<T>> {
  try {
    const { data, error, response } = await call();
    if (response.ok && data !== undefined) return { ok: true, body: data };
    const e = (typeof error === "object" && error !== null ? error : {}) as Record<string, unknown>;
    const why = whyNot(e.error);
    return {
      ok: false,
      why,
      message: why !== "unreachable" && typeof e.message === "string" && e.message ? e.message : UNREACHABLE,
      options: Array.isArray(e.options) ? (e.options as Option[]) : [],
      job: typeof e.job === "string" ? e.job : null,
    };
  } catch {
    return { ok: false, why: "unreachable", message: UNREACHABLE, options: [], job: null };
  }
}

/** After so many looks an open page stops asking by itself: an hour. */
export const MOST_LOOKS = 720;

/** When to ask again: soon while something works, never once all ended. */
export function pace(jobs: LongJob[], looks: number): number | false {
  const works = jobs.some((job) => job.status === "queued" || job.status === "running");
  return works && looks < MOST_LOOKS ? POLL_MS : false;
}

export function useLongJobs() {
  return useQuery({
    queryKey: longKeys.all,
    queryFn: () => said(() => api.GET("/api/me/long")),
    refetchInterval: (q) => (q.state.data?.ok ? pace(q.state.data.body.jobs ?? [], q.state.dataUpdateCount) : false),
  });
}

export function useLongJob(id: string) {
  return useQuery({
    queryKey: longKeys.job(id),
    queryFn: () => said(() => api.GET("/api/me/long/{job}", { params: { path: { job: id } } })),
    refetchInterval: (q) => (q.state.data?.ok ? pace([q.state.data.body], q.state.dataUpdateCount) : false),
  });
}

export function useStartLong() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (ask: { question: string; metric?: string }) => said(() => api.POST("/api/me/long", { body: ask })),
    onSettled: () => qc.invalidateQueries({ queryKey: longKeys.all }),
  });
}

export function useStopLong(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => said<LongJob>(() => api.POST("/api/me/long/{job}/cancel", { params: { path: { job: id } } })),
    onSettled: () => qc.invalidateQueries({ queryKey: longKeys.all }),
  });
}

export function useMyCases() {
  return useQuery({ queryKey: longKeys.cases, queryFn: () => said(() => api.GET("/api/me/cases")) });
}

export function useCase(id: string, open: boolean) {
  return useQuery({
    queryKey: longKeys.case(id),
    enabled: open,
    queryFn: () => said(() => api.GET("/api/me/cases/{case}", { params: { path: { case: id } } })),
  });
}

export function useDeleteCase() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (id: string) => said(() => api.DELETE("/api/me/cases/{case}", { params: { path: { case: id } } })),
    onSettled: () => qc.invalidateQueries({ queryKey: longKeys.cases }),
  });
}
