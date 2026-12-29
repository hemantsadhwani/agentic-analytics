// Opens one address of the app in a test, as somebody. The service is a stand-in: `openScreen` answers each
// path with one recorded body; `src/tower/testkit.ts` has a service that a test can change as it goes.
// End a test with `vi.unstubAllGlobals()`.
import { render } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { vi } from "vitest";
import { json, mockFetch } from "@/agui/mock";
import { AppRoutes } from "@/App";
import { AuthContext, type Auth } from "@/auth/AuthProvider";

const APPROVER: Auth = {
  status: "in", env: "dev", google: true, name: "Asha", approver: true, note: "", token: "t",
  signIn: vi.fn(), signOut: vi.fn(), setServerName: vi.fn(),
};
/** What is different for somebody who is not signed in. */
export const VISITOR: Partial<Auth> = { status: "out", approver: false, token: null, name: "" };

/** The app's own routes at `address`, for a signed-in approver, or for one who differs in `who`. */
export function visit(address: string, who: Partial<Auth> = {}) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AuthContext.Provider value={{ ...APPROVER, ...who }}>
        <MemoryRouter initialEntries={[address]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
}

/** The screen at `address`, over a service that answers each path with its body. Returns the calls it made. */
export function openScreen(address: string, bodies: Record<string, unknown>, who: Partial<Auth> = {}) {
  const service = mockFetch(Object.fromEntries(Object.entries(bodies).map(([path, body]) => [path, () => json(body)])));
  vi.stubGlobal("fetch", service);
  visit(address, who);
  return service.calls;
}
