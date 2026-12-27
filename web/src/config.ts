// /config.json is served by the environment (Terraform writes it; infra/modules/app/web.tf) and
// fetched at start, as the old page did. Never baked into the build. Keys:
//   env: "dev" | "prod";  auth: {domain, client_id, scope, google?} | null (sign-in off)
//   long_investigations: true only when they are on (ADR-0049); else their screen does not exist
import { useQuery } from "@tanstack/react-query";

export type AuthConfig = { domain: string; client_id: string; scope: string; google?: boolean };
export type SiteConfig = { env?: string; auth?: AuthConfig | null; longInvestigations?: boolean };

export async function loadConfig(fetchImpl: typeof fetch = fetch): Promise<SiteConfig> {
  try {
    const r = await fetchImpl("/config.json", { cache: "no-store" });
    if (!r.ok) return {};
    const c = (await r.json()) as unknown;
    if (typeof c !== "object" || c === null) return {};
    const o = c as Record<string, unknown>;
    const a = o.auth as Record<string, unknown> | null | undefined;
    const auth =
      a && typeof a.domain === "string" && typeof a.client_id === "string"
        ? { domain: a.domain, client_id: a.client_id, scope: typeof a.scope === "string" ? a.scope : "openid email", google: a.google === true }
        : null;
    return { env: typeof o.env === "string" ? o.env : undefined, auth, longInvestigations: o.long_investigations === true };
  } catch {
    return {};
  }
}

export function useConfig() {
  return useQuery({ queryKey: ["config"], queryFn: () => loadConfig(), staleTime: Infinity, retry: false });
}
