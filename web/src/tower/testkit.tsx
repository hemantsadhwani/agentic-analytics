// For the tests of this folder: the app's own routes with a fake service that a test can change as it goes.
import { render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";
import { json } from "@/agui/mock";
import type { Board, Case } from "@/api/tower";
import { AppRoutes } from "@/App";
import { AuthContext, type Auth } from "@/auth/AuthProvider";
import { agents, cases, quality, summary } from "@/fixtures/tower";

export const APPROVER: Auth = {
  status: "in", env: "dev", google: true, name: "Asha", approver: true, note: "", token: "t",
  signIn: vi.fn(), signOut: vi.fn(), setServerName: vi.fn(),
};
export const VISITOR: Auth = { ...APPROVER, status: "out", approver: false, token: null, name: "" };

type Answer = Response | unknown;
/** What the service answers, by "GET /path"; change it during a test. */
export type Service = { answers: Record<string, Answer>; sent: { call: string; body: unknown }[] };

/** A service that knows the pages' fixtures and one case with its board. */
export function serve(one?: Case, board?: Board, more: Record<string, Answer> = {}): Service {
  const service: Service = {
    answers: {
      "GET /api/tower/summary": summary,
      "GET /api/tower/cases": cases,
      "GET /api/agents": agents,
      "GET /api/quality": quality,
      ...(one ? { [`GET /api/tower/cases/${one.id}`]: one, [`GET /api/tower/cases/${one.id}/board`]: board } : {}),
      ...more,
    },
    sent: [],
  };
  vi.stubGlobal("fetch", (async (request: Request) => {
    const call = `${request.method} ${new URL(request.url).pathname}`;
    service.sent.push({ call, body: request.method === "GET" ? null : await request.clone().json().catch(() => null) });
    const answer = service.answers[call];
    if (answer instanceof Response) return answer.clone();
    return answer === undefined ? json({ error: "not_found", message: "No such thing here." }, 404) : json(answer);
  }) as typeof fetch);
  return service;
}

/** Opens one address of the app as `who`. */
export function visit(path: string, who: Auth = APPROVER) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={client}>
      <AuthContext.Provider value={who}>
        <MemoryRouter initialEntries={[path]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}
