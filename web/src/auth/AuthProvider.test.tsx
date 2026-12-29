// Who asks: the whole app with its real sign-in, over a service that answers a person and a visitor
// differently, as the real one does.
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { json } from "@/agui/mock";
import { App } from "@/App";
import { approvals, audit, boardsByStep, casesByStep, cases, quality, summary } from "@/fixtures/tower";

vi.mock("./oidc", async (original) => ({ ...(await original<typeof import("./oidc")>()), signOutRedirect: vi.fn() })); // it leaves the page

const DOMAIN = "https://sign-in.example";
const CONFIG = { env: "dev", auth: { domain: DOMAIN, client_id: "web", scope: "email", google: true } };
const waiting = casesByStep.wait_for_person;
const CASE = `/api/tower/cases/${waiting.id}`;
const NOTHING_HERE = "No such thing here.";
const AS_A_PERSON: Record<string, unknown> = {
  "/api/tower/summary": summary,
  "/api/tower/cases": cases,
  [CASE]: waiting,
  [`${CASE}/board`]: boardsByStep.wait_for_person,
  "/api/tower/approvals": approvals,
  "/api/tower/audit": audit,
};
const AS_A_VISITOR: Record<string, unknown> = {
  "/api/tower/summary": { open_cases: 0, approvals_waiting: 0, agents_at_work: 0, cost_today_usd: 0 },
  "/api/tower/cases": { cases: [] },
};

type Asked = { path: string; as: "person" | "visitor" };
let asked: Asked[];
const askedAs = (who: Asked["as"]) => asked.filter((one) => one.as === who).map((one) => one.path);

async function answer(request: Request): Promise<Response> {
  const path = new URL(request.url).pathname;
  if (path === "/api/quality") return json(quality); // the same for everybody
  const as = request.headers.has("authorization") ? "person" : "visitor";
  asked.push({ path, as });
  if (as === "visitor") await new Promise((later) => setTimeout(later, 50)); // still on its way when the sign-in is known
  const body = (as === "person" ? AS_A_PERSON : AS_A_VISITOR)[path];
  if (body) return json(body);
  if (path === "/api/tower/approvals" || path === "/api/tower/audit") return json({ error: "not_signed_in", message: "Please sign in." }, 401);
  return json({ error: "not_found", message: NOTHING_HERE }, 404);
}

/** A sign-in that an earlier load of the page left in this tab. */
function storedSignIn(seconds = 3600) {
  const claims = btoa(JSON.stringify({ username: "asha", "cognito:groups": ["approver"] }));
  const user = { access_token: `e30.${claims}.s`, token_type: "Bearer", scope: "email", profile: { sub: "u-1" }, expires_at: Math.floor(Date.now() / 1000) + seconds };
  sessionStorage.setItem(`aref.auth.user:${DOMAIN}:web`, JSON.stringify(user));
}

/** A fresh load of the page at `address`. */
function load(address: string) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false, retry: 1 } } })}>
      <MemoryRouter initialEntries={[address]}><App /></MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  asked = [];
  vi.stubGlobal("fetch", (async (input: RequestInfo | URL) => (input instanceof Request ? answer(input) : json(CONFIG))) as typeof fetch);
});
afterEach(() => {
  sessionStorage.clear();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("a fresh load of the page with a stored sign-in", () => {
  it("the control room shows the person's waiting cases, and never asks as a visitor", async () => {
    storedSignIn();
    load("/");
    expect(await screen.findByRole("button", { name: new RegExp(waiting.title) })).toBeInTheDocument();
    expect(screen.getByText("Approver")).toBeInTheDocument();
    expect(askedAs("visitor")).toEqual([]);
  });

  it("a case opens by its address, and is never said to be missing", async () => {
    storedSignIn();
    load(`/cases/${waiting.id}`);
    const said: string[] = [];
    const watcher = new MutationObserver(() => said.push(document.body.textContent ?? ""));
    watcher.observe(document.body, { childList: true, subtree: true, characterData: true });
    expect(await screen.findByRole("heading", { level: 1, name: waiting.title })).toBeInTheDocument();
    watcher.disconnect();
    expect(said.filter((text) => text.includes(NOTHING_HERE))).toEqual([]);
    expect(askedAs("visitor")).toEqual([]);
  });

  it.each([["/cases", waiting.title], ["/approvals", waiting.title]])("%s asks as the person from the first request on", async (address, shown) => {
    storedSignIn();
    load(address);
    expect(await screen.findByText(shown)).toBeInTheDocument();
    expect(askedAs("visitor")).toEqual([]);
  });
});

describe("somebody who is not signed in", () => {
  it("is asked for as a visitor, once it is known", async () => {
    load("/");
    expect(await screen.findByText(/^There is no open case/)).toBeInTheDocument();
    expect(askedAs("visitor")).toEqual(expect.arrayContaining(["/api/tower/summary", "/api/tower/cases"]));
  });

  it("is a visitor too when the stored sign-in cannot be read", async () => {
    sessionStorage.setItem(`aref.auth.user:${DOMAIN}:web`, "{ broken");
    load("/");
    expect(await screen.findByText(/^There is no open case/)).toBeInTheDocument();
  });

  it("is offered to sign in where a ticket's link leads to a case that is not here", async () => {
    load(`/cases/${waiting.id}`);
    expect(await screen.findByText(NOTHING_HERE)).toBeInTheDocument();
    expect(screen.getByText(/sign in to see it\.$/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: "Continue with Google" })).toHaveLength(2); // in the header, and here
  });
});

describe("the end of a sign-in", () => {
  it("signing out takes the person's cases off the screen", async () => {
    storedSignIn();
    load("/");
    await screen.findByRole("button", { name: new RegExp(waiting.title) });
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(screen.queryByText(waiting.title)).not.toBeInTheDocument();
    expect(askedAs("visitor")).toEqual([]); // the page leaves; it asks again when it is back
  });

  it("a sign-in that has expired says so, and the page goes on as a visitor's", async () => {
    storedSignIn();
    load("/");
    await userEvent.click(await screen.findByRole("button", { name: new RegExp(waiting.title) }));
    await screen.findByRole("button", { name: "Approve" });
    vi.useFakeTimers({ toFake: ["Date"], now: Date.now() + 3_600_000 });
    await userEvent.click(screen.getByRole("link", { name: "Cases" }));
    expect(await screen.findByText("Your sign-in has expired. Please sign in again.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("There is no case yet.")).toBeInTheDocument());
    expect(screen.queryByText(waiting.title)).not.toBeInTheDocument();
  });
});
