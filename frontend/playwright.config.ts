import { defineConfig } from "@playwright/test";
const engine = process.env.KOSH_BROWSER_ENGINE;
const browserName =
  engine === "webkit" || engine === "firefox" ? engine : "chromium";
export default defineConfig({
  testDir: "./product-tests",
  workers: 1,
  fullyParallel: false,
  timeout: 180000,
  expect: { timeout: 15000 },
  reporter: [
    ["list"],
    [
      "json",
      {
        outputFile: `${process.env.KOSH_EVIDENCE_DIR ?? "../.local/final"}/browser-results${browserName === "chromium" ? "" : `-${browserName}`}.json`,
      },
    ],
  ],
  use: {
    browserName,
    headless: true,
    // A control that never appears should fail its test quickly, not use up the whole limit.
    actionTimeout: 15000,
    viewport: { width: 1440, height: 1000 },
    launchOptions:
      browserName !== "chromium"
        ? {}
        : {
            executablePath:
              process.env.KOSH_BROWSER ?? "/usr/bin/google-chrome",
            args: ["--disable-background-networking", "--disable-sync"],
          },
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
});
