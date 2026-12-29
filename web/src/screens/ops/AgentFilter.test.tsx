import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { opsWithAgents } from "@/fixtures/opsAgents";
import { opsBody } from "@/fixtures/trace";
import { openScreen } from "@/test/openScreen";

const recent = async () => within(await screen.findByRole("table", { name: "Recent answers" })).getAllByRole("row").slice(1);
afterEach(() => vi.unstubAllGlobals());

describe("the agent filter on Operations", () => {
  it("shows only the answers the agent worked on, with its own prompts and their hashes", async () => {
    openScreen("/ops", { "/api/ops": opsWithAgents });
    expect(await recent()).toHaveLength(3);
    await userEvent.selectOptions(screen.getByLabelText("Agent"), "Sales chat");
    expect(await recent()).toHaveLength(2);
    await userEvent.selectOptions(screen.getByLabelText("Agent"), "Investigation");
    const [only, ...others] = await recent();
    expect(others).toEqual([]);
    expect(only).toHaveTextContent("planner 9f2c41d07a3bwriter 51be0c77d2e9");
    expect(only).not.toHaveTextContent("document_answer");
    await userEvent.selectOptions(screen.getByLabelText("Agent"), "All agents");
    expect(await recent()).toHaveLength(3);
  });

  it("opens with the agent of the address, also when it has no answer here", async () => {
    openScreen("/ops?agent=report", { "/api/ops": opsWithAgents });
    expect(await screen.findByLabelText("Agent")).toHaveDisplayValue("Report");
    expect(screen.getAllByText("Report worked on none of these answers.")).toHaveLength(2);
  });

  it("says so when no answer names its agent", async () => {
    openScreen("/ops", { "/api/ops": opsBody });
    expect(await screen.findByText(/^No answer below names its agent yet/)).toBeInTheDocument();
  });
});
