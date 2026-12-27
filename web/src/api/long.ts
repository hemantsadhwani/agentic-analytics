// Long investigations and past cases (ADR-0049) over the typed client. The types come from
// openapi.json (`npm run gen`); the service builds every field by code
// (agentic_reporting/long_investigation/views.py).
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import { POLL_MS } from "./queries";
import type { components } from "./schema";

export type LongJob = components["schemas"]["LongJob"];
export type LongJobs = components["schemas"]["LongJobs"];
export type PastCase = components["schemas"]["PastCase"];
export type Option = { label?: string; metric?: string; rephrase?: string };
export type Said<T> = { ok: true; body: T } | { ok: false; message: string; options: Option[]; job: string | null };

export const longKeys = {
  all: ["me", "long"] as const,
  job: (id: string) => ["me", "long", id] as const,
  cases: ["me", "cases"] as const,
  case: (id: string) => ["me", "cases", id] as const,
};

const UNREACHABLE = "The service could not be reached just now.";

type Reply<T> = { data?: T; error?: unknown; response: Response };

/** The body, or the service's own words for its refusal. */
export async function said<T>(call: () => Promise<Reply<T>>): Promise<Said<T>> {
  try {
    const { data, error, response } = await call();
    if (response.ok && data !== undefined) return { ok: true, body: data };
    const e = (typeof error === "object" && error !== null ? error : {}) as Record<string, unknown>;
    return {
      ok: false,
      message: typeof e.message === "string" && e.message ? e.message : UNREACHABLE,
      options: Array.isArray(e.options) ? (e.options as Option[]) : [],
      job: typeof e.job === "string" ? e.job : null,
    };
  } catch {
    return { ok: false, message: UNREACHABLE, options: [], job: null };
  }
}

/** Something may still change: it runs, or a decision was made that the job has not done yet. */
export const moves = (job: LongJob) => job.status === "queued" || job.status === "running" || (job.status === "waiting" && !!job.decision);

export function useLongJobs() {
  return useQuery({
    queryKey: longKeys.all,
    queryFn: () => said(() => api.GET("/api/me/long")),
    refetchInterval: (q) => (q.state.data?.ok && (q.state.data.body.jobs ?? []).some(moves) ? POLL_MS : false),
  });
}

export function useLongJob(id: string) {
  return useQuery({
    queryKey: longKeys.job(id),
    queryFn: () => said(() => api.GET("/api/me/long/{job}", { params: { path: { job: id } } })),
    refetchInterval: (q) => (q.state.data?.ok && moves(q.state.data.body) ? POLL_MS : false),
  });
}

export function useStartLong() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (ask: { question: string; metric?: string }) => said(() => api.POST("/api/me/long", { body: ask })),
    onSettled: () => qc.invalidateQueries({ queryKey: longKeys.all }),
  });
}

/** Stop, approve or reject one job. */
export function useSayLong(id: string) {
  const qc = useQueryClient();
  const path = { job: id };
  return useMutation({
    mutationFn: (what: { decision: "cancel" | "approve" | "reject"; note?: string }) =>
      said<LongJob>(() =>
        what.decision === "cancel"
          ? api.POST("/api/me/long/{job}/cancel", { params: { path } })
          : api.POST("/api/me/long/{job}/decision", { params: { path }, body: { decision: what.decision, note: what.note ?? "" } }),
      ),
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
