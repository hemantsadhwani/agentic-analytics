import { defineConfig, devices } from "@playwright/test";

// Default: the built app (`vite preview`, which sends the strict CSP) with /api and
// /config.json mocked in the browser. The "real" project runs ONLY when BASE_URL is set, e.g.
//   BASE_URL=https://d1u48d0s5pms0q.cloudfront.net npx playwright test --project=real
const real = process.env.BASE_URL;

export default defineConfig({
  testDir: "tests/e2e",
  outputDir: "test-results",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: [["list"]],
  use: { trace: "retain-on-failure" },
  webServer: {
    command: "npm run build && npm run preview",
    url: "http://localhost:4173",
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
  },
  projects: [
    {
      name: "mocked",
      testIgnore: /real\//,
      use: { ...devices["Desktop Chrome"], baseURL: "http://localhost:4173" },
    },
    {
      // the same tests with wide letters, as on Linux (tests/e2e/wide_font.ts)
      name: "wide-font",
      testIgnore: /real\//,
      use: { ...devices["Desktop Chrome"], baseURL: "http://localhost:4173" },
    },
    ...(real
      ? [{ name: "real", testMatch: /real\/.*\.spec\.ts/, use: { ...devices["Desktop Chrome"], baseURL: real } }]
      : []),
  ],
});
