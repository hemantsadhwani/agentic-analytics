// For the tests of the tower: a fake service that a test can change as it goes.
import { vi } from "vitest";
import { json } from "@/agui/mock";
import type { Board, Case } from "@/api/tower";
import { agents, cases, quality, summary } from "@/fixtures/tower";

type Answer = Response | unknown;
/** What the service answers, by "GET /path"; change it during a test. */
export type Service = { answers: Record<string, Answer>; sent: { call: string; body: unknown }[] };

/** What the front door says when everybody together asks more than it lets through: raw words, and no code. */
export const tooMany = () => json({ message: "Too Many Requests" }, 429);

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
