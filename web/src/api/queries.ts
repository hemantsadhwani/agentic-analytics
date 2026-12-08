// TanStack Query hooks over the typed client. Keys are the route names.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "./client";
import {
  readHealth,
  readMemory,
  readMessage,
  readReport,
  readReports,
  readThread,
  readThreadId,
  readThreads,
} from "./views";

export const keys = {
  health: ["health"] as const,
  threads: ["me", "threads"] as const,
  thread: (id: string) => ["me", "thread", id] as const,
  memory: ["me", "memory"] as const,
  reports: ["reports"] as const,
  report: (id: string) => ["reports", id] as const,
};

export function useHealth() {
  return useQuery({
    queryKey: keys.health,
    queryFn: async () => {
      const { data, response } = await api.GET("/api/health");
      if (!response.ok) throw new Error(String(response.status));
      return readHealth(data);
    },
    retry: false,
  });
}

export function useThreads(enabled: boolean) {
  return useQuery({
    queryKey: keys.threads,
    enabled,
    queryFn: async () => readThreads((await api.GET("/api/me/threads")).data),
  });
}

export function useThread(id: string | null) {
  return useQuery({
    queryKey: keys.thread(id ?? ""),
    enabled: !!id,
    queryFn: async () => {
      const { data, response } = await api.GET("/api/me/threads/{thread}", { params: { path: { thread: id ?? "" } } });
      return { ok: response.ok, ...readThread(response.ok ? data : undefined) };
    },
  });
}

export function useMemory(enabled: boolean) {
  return useQuery({
    queryKey: keys.memory,
    enabled,
    queryFn: async () => readMemory((await api.GET("/api/me/memory")).data),
  });
}

export function useReports(enabled: boolean) {
  return useQuery({
    queryKey: keys.reports,
    enabled,
    queryFn: async () => readReports((await api.GET("/api/reports")).data),
  });
}

export const POLL_MS = 5000; // as web.js: a running report is checked every 5 seconds

export function useReport(id: string | null) {
  const qc = useQueryClient();
  return useQuery({
    queryKey: keys.report(id ?? ""),
    enabled: !!id,
    queryFn: async () => {
      const { data, error, response } = await api.GET("/api/reports/{thread}", { params: { path: { thread: id ?? "" } } });
      if (!response.ok) return { ok: false as const, message: readMessage(error, "Not found.") };
      const r = readReport(data);
      if (r.status !== "queued" && r.status !== "running") void qc.invalidateQueries({ queryKey: keys.reports, exact: true });
      return { ok: true as const, run: r };
    },
    refetchInterval: (q) => {
      const d = q.state.data;
      if (d && d.ok && (d.run.status === "queued" || d.run.status === "running")) {
        void qc.invalidateQueries({ queryKey: keys.reports, exact: true });
        return POLL_MS;
      }
      return false;
    },
  });
}

export function useStartRun() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (skill: string) => {
      const { data, error, response } = await api.POST("/api/reports/run", { body: { skill } });
      return response.status === 202
        ? { ok: true as const, thread: readThreadId(data) }
        : { ok: false as const, message: readMessage(error, "Could not start.") };
    },
    onSettled: () => qc.invalidateQueries({ queryKey: keys.reports, exact: true }),
  });
}

export function useDecision(thread: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { decision: "approve" | "reject"; note: string }) => {
      const { error, response } = await api.POST("/api/reports/{thread}/decision", {
        params: { path: { thread } },
        body: { decision: v.decision, note: v.note },
      });
      // openapi-fetch puts a non-2xx body in `error`: the service's Problem {error, message}
      return response.ok ? { ok: true as const } : { ok: false as const, message: readMessage(error, "Refused.") };
    },
    onSuccess: (r) => {
      if (r.ok) {
        void qc.invalidateQueries({ queryKey: keys.report(thread) });
        void qc.invalidateQueries({ queryKey: keys.reports, exact: true });
      }
    },
  });
}
