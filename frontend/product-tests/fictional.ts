import { test as base, expect } from "@playwright/test";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { createInterface } from "node:readline";
import { mkdir } from "node:fs/promises";
import { resolve } from "node:path";

export { expect };
export const test = base.extend<{
  sample:
    | "regular"
    | "performance"
    | "beginner"
    | "journal"
    | "news"
    | "connections"
    | "first-run"
    | "empty";
  /** Figures for a goal depend on the date, so tests that quote them use one day. */
  fixedDay: boolean;
  book: { origin: string; directory: string };
}>({
  sample: ["regular", { option: true }],
  fixedDay: [false, { option: true }],
  book: async ({ page, browserName, sample, fixedDay }, use, info) => {
    // The page's clock has to agree with the book's. Timers keep running.
    if (fixedDay) await page.clock.setFixedTime("2026-12-27T12:00:00+05:30");
    const directory = resolve(
      process.env.KOSH_EVIDENCE_DIR ?? "../.local/companion-reviews",
      browserName,
      info.title.replace(/[^a-zA-Z0-9]+/g, "-"),
    );
    await mkdir(directory, { recursive: true });
    const server = spawn(
      "../.venv/bin/python",
      ["news", "connections", "first-run"].includes(sample)
        ? ["product-tests/news_server.py", `--${sample}`]
        : [
            "../scripts/browser_server.py",
            "--port",
            "0",
            ...(sample === "empty" ? [] : ["--companion", sample]),
            ...(fixedDay ? ["--fixed-day"] : []),
          ],
      {
        stdio: ["ignore", "pipe", "inherit"],
        env: {
          ...process.env,
          KOSH_OFFLINE: "1",
          KOSH_OLLAMA_ENABLED: "0",
          KOSH_NEWS_ENABLED: "0",
          KOSH_MODEL_ENABLED: "0",
          KOSH_FREE_MODEL_ENABLED: "0",
          KOSH_ASSISTANT_ENABLED: "0",
          KOSH_GDELT_ENABLED: "0",
          KOSH_RESEARCH_LIVE: "0",
        },
      },
    );
    const output = createInterface({ input: server.stdout });
    const closed = once(server, "close");
    const issues: string[] = [];
    try {
      const origin = await Promise.race([
        once(output, "line").then(([line]) => String(line)),
        closed.then(() => {
          throw Error("Disposable book did not start");
        }),
      ]);
      expect(origin).toMatch(/^http:\/\/127\.0\.0\.1:\d+$/);
      await page.route("**/*", (route) => {
        if (new URL(route.request().url()).origin === origin)
          return route.continue();
        issues.push("Unexpected external request");
        return route.abort();
      });
      page.on("pageerror", (e) => issues.push(e.name + " " + e.message));
      await use({ origin, directory });
      expect(issues).toEqual([]);
    } finally {
      output.close();
      server.kill();
      await closed;
    }
  },
});
