import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { cases, casesByStep, otherCases } from "@/fixtures/tower";
import { visit } from "@/test/app";
import { serve } from "@/tower/testkit";

afterEach(() => vi.unstubAllGlobals());

const press = async (name: string) => userEvent.click(await screen.findByRole("button", { name }));
const titles = () => within(screen.getByRole("list", { name: "Cases" })).getAllByRole("link").map((link) => link.textContent);

it("shows every case, and marks a replay in words", async () => {
  serve();
  visit("/cases");
  expect(await screen.findAllByText("Replay")).toHaveLength(cases.cases.filter((one) => one.replay_run).length + 1); // the filter
  expect(titles()).toHaveLength(cases.cases.length);
});

it("keeps only the live cases that wait for a person", async () => {
  serve();
  visit("/cases");
  await press("Waiting for a person");
  expect(titles()).toEqual([casesByStep.wait_for_person, otherCases.draft_refused, otherCases.live_data_gap].map((one) => one.title));
  await press("Live");
  expect(titles()).toEqual([otherCases.live_data_gap.title]);
});

it("says of a kept yes that it is approved, not that it needs a person", async () => {
  const kept = { ...cases.cases.find((one) => one.yes_kept)!, status: "wait_for_person" as const };
  serve(undefined, undefined, { "GET /api/tower/cases": { cases: [kept] } });
  visit("/cases");
  expect(await screen.findByText("Approved, no ticket yet")).toBeInTheDocument();
  expect(screen.queryByText("Needs a person")).not.toBeInTheDocument();
  await press("Waiting for a person");
  expect(await screen.findByText("No case fits this choice.")).toBeInTheDocument();
});

it("reads its choice from the address, and says when nothing fits", async () => {
  serve();
  visit("/cases?state=closed&source=live");
  expect(await screen.findByText("No case fits this choice.")).toBeInTheDocument();
});
