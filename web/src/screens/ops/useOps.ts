// TanStack Query hooks for the Operations page, over the typed client (public routes, no
// token). openapi.json declares both routes but not their 200 bodies (the service returns a
// raw Response), so the bodies are read field by field in ./types, as src/api/views.ts does.
import { useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";
import { readOps, readOpsTrace, type OpsTrace, type OpsView } from "./types";

export const OPS_REFRESH_MS = 30_000;

export const opsKeys = {
  ops: ["ops"] as const,
  trace: (key: string) => ["ops", "trace", key] as const,
};

export async function fetchOps(): Promise<OpsView> {
  const { data, response } = await api.GET("/api/ops");
  if (!response.ok) throw new Error(String(response.status));
  const v = readOps(data);
  if (!v) throw new Error("the reply was not understood");
  return v;
}

export type TraceResult = { ok: true; view: OpsTrace } | { ok: false; gone: boolean };

export async function fetchOpsTrace(key: string): Promise<TraceResult> {
  const { data, response } = await api.GET("/api/ops/trace/{key}", { params: { path: { key } } });
  if (response.status === 404) return { ok: false, gone: true };
  const view = response.ok ? readOpsTrace(data) : null;
  return view ? { ok: true, view } : { ok: false, gone: false };
}

export function useOps() {
  return useQuery({ queryKey: opsKeys.ops, queryFn: fetchOps, refetchInterval: OPS_REFRESH_MS, retry: false });
}

export function useOpsTrace(key: string | null) {
  return useQuery({
    queryKey: opsKeys.trace(key ?? ""),
    enabled: !!key,
    queryFn: () => fetchOpsTrace(key ?? ""),
    staleTime: Infinity, // a finished answer's trace does not change
    retry: false,
  });
}
