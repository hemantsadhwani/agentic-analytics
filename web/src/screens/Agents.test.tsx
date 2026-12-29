import { screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { agents, quality } from "@/fixtures/tower";
import { openScreen } from "@/test/app";

const cardOf = (name: string) => screen.findByRole("article", { name });
afterEach(() => vi.unstubAllGlobals());

describe("Agents", () => {
  it("says of one agent what it is, how it works and why, what it may use, and how it did", async () => {
    openScreen("/agents", { "/api/agents": agents, "/api/quality": quality });
    const card = await cardOf("Investigation");
    expect(card).toHaveTextContent("owned by Sales control tower");
    expect(card).toHaveTextContent("Parallel workflow. The checks do not need each other, so they run at the same time.");
    expect(card).toHaveTextContent("forecast_vs_actualreads");
    expect(card).toHaveTextContent("Demand agent, over A2A");
    expect(card).toHaveTextContent("PromptsNoneSkillsinvestigate-a-change 71df984613ec");
    expect(card).toHaveTextContent("14 steps, $0.02, 75 seconds");
    expect(card).toHaveTextContent("Runs: 12Errors: 0Median time: 24 sModel cost: $0.0412");
    expect(within(card).getByRole("link", { name: "See the answers of Investigation" })).toHaveAttribute("href", "/ops?agent=investigation");
  });

  it("says of an agent without a dollar limit what applies, and names its prompt and its test of today", async () => {
    openScreen("/agents", { "/api/agents": agents, "/api/quality": quality });
    const card = await cardOf("Demand agent");
    expect(card).toHaveTextContent("14 steps, 75 secondsDollars: none for one run. A daily limit applies instead.");
    expect(card).toHaveTextContent(`note ${agents.agents[1]!.prompt_hashes.note}`);
    expect(card).toHaveTextContent("Runs: 5Errors: 1");
  });

  it("names the model calls whose trace has no stamp", async () => {
    openScreen("/agents", { "/api/agents": agents, "/api/quality": quality });
    for (const call of agents.calls_without_stamp) expect(await screen.findByText(call)).toBeInTheDocument();
  });

  it("marks the one tool that writes", async () => {
    openScreen("/agents", { "/api/agents": agents, "/api/quality": quality });
    expect(await cardOf("Action")).toHaveTextContent("open_ticketwrites");
  });

  it("shows the newest score beside the pass mark, and says when there is no measurement", async () => {
    openScreen("/agents", { "/api/agents": agents, "/api/quality": { ...quality, scores: [...quality.scores].reverse() } });
    expect(await cardOf("Investigation")).toHaveTextContent("Last score: 97% in release-abc1234 · pass mark 90%");
    expect(await cardOf("Demand agent")).toHaveTextContent("Last score: not measured yet");
    expect(await cardOf("Action")).toHaveTextContent("Last 24 hoursNo numbers yet");
  });

  it("still shows the cards when the scores cannot be read", async () => {
    openScreen("/agents", { "/api/agents": agents });
    expect(await cardOf("Investigation")).toHaveTextContent("Last score: not available now");
  });

  it("names the watcher as code, outside the agents", async () => {
    openScreen("/agents", { "/api/agents": agents, "/api/quality": quality });
    expect(screen.getByRole("region", { name: /^The watcher/ })).toHaveTextContent("Code, not an agent");
    const team = await screen.findByRole("region", { name: "The agents" });
    expect(within(team).getAllByRole("article")).toHaveLength(agents.agents.length);
    expect(within(team).queryByText(/watcher/i)).not.toBeInTheDocument();
  });
});
