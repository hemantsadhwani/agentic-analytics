// Against a real site. Runs only with BASE_URL set (see playwright.config.ts), never by default:
//   BASE_URL=https://d1u48d0s5pms0q.cloudfront.net npx playwright test --project=real
// One real question: it spends a little of the site's daily model budget.
import { expect, test } from "@playwright/test";

test("?q= asks and an answer arrives (AG-UI or the compatibility path)", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  await page.goto("/ask?q=" + encodeURIComponent("What were internet sales by product category in 2013?"));
  await expect(page.getByRole("article", { name: /internet sales by product category/i })).toBeVisible({ timeout: 60_000 });
  await expect(page.getByText(/Answered|Asks back|Refused/).first()).toBeVisible();
  expect(errors.filter((e) => /Content Security Policy/i.test(e))).toEqual([]);
});

test("/privacy.html and /config.json are served", async ({ request }) => {
  expect((await request.get("/privacy.html")).status()).toBe(200);
  const cfg = await (await request.get("/config.json")).json();
  expect(typeof cfg.env).toBe("string");
});
