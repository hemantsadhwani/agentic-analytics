import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";
import { byCategory, eventsFor } from "@/fixtures/answers";
import { compatState } from "./compat";
import { mockFetch, replay } from "./mock";
import { makeRunInput, resetAguiAvailability } from "./run";
import { useAgui } from "./useAgui";

beforeEach(() => resetAguiAvailability());

const base = (f: typeof fetch) => ({
  endpoint: "/api/agui",
  fallback: "/api/ask",
  input: makeRunInput("q"),
  fallbackBody: { question: "q" },
  adapt: (b: unknown) => ({ state: compatState(b) }),
  fetchImpl: f,
});

describe("useAgui", () => {
  it("exposes {steps, state, status, error} as the stream arrives", async () => {
    const f = mockFetch({ "/api/agui": () => replay(eventsFor(byCategory)) });
    const { result } = renderHook(() => useAgui());
    expect(result.current.status).toBe("idle");
    await act(async () => {
      await result.current.run(base(f));
    });
    await waitFor(() => expect(result.current.status).toBe("done"));
    expect(result.current.state?.blocks).toHaveLength(byCategory.blocks.length);
    expect(result.current.steps).toHaveLength(6);
    expect(result.current.error).toBeNull();
  });

  it("RUN_ERROR and a dropped stream land in error", async () => {
    const f = mockFetch({
      "/api/agui": () => replay([{ type: "RUN_STARTED" }, { type: "RUN_ERROR", message: "Paused by the owner.", code: "paused" }]),
    });
    const { result } = renderHook(() => useAgui());
    await act(async () => {
      await result.current.run(base(f));
    });
    expect(result.current.status).toBe("error");
    expect(result.current.error?.message).toBe("Paused by the owner.");

    const g = mockFetch({ "/api/agui": () => replay(eventsFor(byCategory), { dropAfter: 2 }) });
    await act(async () => {
      await result.current.run(base(g));
    });
    expect(result.current.error?.kind).toBe("dropped");
  });

  it("reset clears the run", async () => {
    const f = mockFetch({ "/api/agui": () => replay(eventsFor(byCategory)) });
    const { result } = renderHook(() => useAgui());
    await act(async () => {
      await result.current.run(base(f));
    });
    act(() => result.current.reset());
    expect(result.current.status).toBe("idle");
    expect(result.current.state).toBeNull();
  });
});
