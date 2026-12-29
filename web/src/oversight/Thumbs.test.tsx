import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { json, mockFetch } from "@/agui/mock";
import type { RunSnapshot } from "@/agui/run";
import { AnswerView } from "@/blocks/AnswerView";
import { byCategory } from "@/fixtures/answers";
import { feedbackKept } from "@/fixtures/tower";
import { sqlTrace } from "@/fixtures/trace";
import { Thumbs } from "./Thumbs";

const CASE = { kind: "case", id: "C-d9fb0fc2d7" } as const;
const up = () => screen.getByRole("button", { name: "Helpful" });
const down = () => screen.getByRole("button", { name: "Not helpful" });

function serve(reply: () => Response = () => json(feedbackKept, 201)) {
  const service = mockFetch({ "/api/feedback": reply });
  vi.stubGlobal("fetch", service);
  return service.calls;
}
afterEach(() => vi.unstubAllGlobals());

describe("the thumbs", () => {
  it("one press keeps a thumb, the same press again does nothing, the other one changes it", async () => {
    const calls = serve();
    const user = userEvent.setup();
    render(<Thumbs subject={CASE} />);
    await user.click(up());
    expect(await screen.findByText("Thank you. You said: helpful.")).toBeInTheDocument();
    expect(up()).toHaveAttribute("aria-pressed", "true");
    await user.click(up());
    await user.click(down());
    expect(await screen.findByText("Thank you. You said: not helpful.")).toBeInTheDocument();
    expect(up()).toHaveAttribute("aria-pressed", "false");
    expect(down()).toHaveAttribute("aria-pressed", "true");
    expect(calls.map((call) => call.body)).toEqual([
      { signal: "thumb_up", subject: CASE },
      { signal: "thumb_down", subject: CASE },
    ]);
  });

  it("shows the service's words and takes the thumb back when it was not kept", async () => {
    serve(() => json({ error: "not_found", message: "No such thing here." }, 404));
    render(<Thumbs subject={CASE} />);
    await userEvent.click(down());
    expect(await screen.findByText("No such thing here.")).toBeInTheDocument();
    expect(down()).toHaveAttribute("aria-pressed", "false");
  });
});

describe("the thumbs on an answer", () => {
  const traced = { ...byCategory, blocks: [...byCategory.blocks, sqlTrace] };
  const show = (state: RunSnapshot["state"], status: RunSnapshot["status"] = "done") =>
    render(<AnswerView run={{ steps: [], state, status, error: null, mode: "agui" }} question="" />);

  it("send the id of the answer's own trace", async () => {
    const calls = serve();
    show(traced);
    await userEvent.click(up());
    expect(calls[0]?.body).toEqual({ signal: "thumb_up", subject: { kind: "answer", id: sqlTrace.trace_id } });
  });

  it("are not there for an answer without a trace, or before the answer is finished", () => {
    const { unmount } = show(byCategory);
    expect(screen.queryByRole("button", { name: "Helpful" })).not.toBeInTheDocument();
    unmount();
    show(traced, "running");
    expect(screen.queryByRole("button", { name: "Helpful" })).not.toBeInTheDocument();
  });
});
