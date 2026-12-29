// Opens one address of the app over a service that answers each path with one recorded body.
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

/** The screen at `address`. Returns the calls it made. End the test with `vi.unstubAllGlobals()`. */
export function openScreen(address: string, bodies: Record<string, unknown>, who: Partial<Auth> = {}) {
  const service = mockFetch(Object.fromEntries(Object.entries(bodies).map(([path, body]) => [path, () => json(body)])));
  vi.stubGlobal("fetch", service);
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <AuthContext.Provider value={{ ...APPROVER, ...who }}>
        <MemoryRouter initialEntries={[address]}>
          <AppRoutes />
        </MemoryRouter>
      </AuthContext.Provider>
    </QueryClientProvider>,
  );
  return service.calls;
}
