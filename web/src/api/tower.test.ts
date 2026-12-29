import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { cases, replay } from "@/fixtures/tower";
import { setSession } from "./client";
import { listCases, startReplay } from "./tower";

let sent: Request[] = [];
const onExpired = vi.fn();

function serve(body: unknown, status = 200) {
  vi.stubGlobal("fetch", (async (request: Request) => {
    sent.push(request);
    return json(body, status);
  }) as typeof fetch);
}

beforeEach(() => {
  sent = [];
  onExpired.mockClear();
});
afterEach(() => {
  setSession({ token: () => null, expired: () => false, onExpired: () => {} });
  vi.unstubAllGlobals();
});

describe("who the tower's calls come from", () => {
  it("a visitor sends the same session every time, and no token", async () => {
    setSession({ token: () => null, expired: () => false, onExpired });
    serve(replay, 202);
    expect(await startReplay()).toEqual({ ok: true, body: replay });
    await startReplay();
    const sessions = sent.map((request) => request.headers.get("x-visitor-session"));
    expect(sessions[0]).toMatch(/^[A-Za-z0-9-]{16,64}$/);
    expect(sessions[1]).toBe(sessions[0]);
    expect(sent[0]!.headers.has("authorization")).toBe(false);
    expect(onExpired).not.toHaveBeenCalled();
  });

  it("a signed-in person sends the token, and no session", async () => {
    setSession({ token: () => "t", expired: () => false, onExpired });
    serve(cases);
    await listCases();
    expect(sent[0]!.url).toContain("/api/tower/cases");
    expect(sent[0]!.headers.get("authorization")).toBe("Bearer t");
    expect(sent[0]!.headers.has("x-visitor-session")).toBe(false);
  });

  it("a refused token ends the sign-in", async () => {
    setSession({ token: () => "t", expired: () => false, onExpired });
    serve({ error: "not_signed_in", message: "Please sign in." }, 401);
    expect(await listCases()).toMatchObject({ ok: false, message: "Please sign in." });
    expect(onExpired).toHaveBeenCalledOnce();
  });
});
