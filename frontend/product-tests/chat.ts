import AxeBuilder from "@axe-core/playwright";
import type { Page, Request } from "@playwright/test";
import { expect } from "./fictional";

/** Everything a test needs from the assistant, found the way a person would find it. */
export function chatOn(page: Page) {
  const panel = page.locator("#assistant");
  const input = panel.getByLabel("Your question");
  const log = panel.getByRole("log");
  const turns = log.locator("article");
  const requests: Request[] = [];
  page.on("request", (request) => {
    if (request.url().endsWith("/api/companion/ask")) requests.push(request);
  });
  return {
    panel,
    input,
    log,
    turns,
    requests,
    async open() {
      await page.getByRole("button", { name: "Ask Kosh" }).click();
      await expect(input).toBeVisible();
      await expect(log.getByText("Loading your conversations")).toHaveCount(0);
    },
    /** Sends a question and waits until its answer and every page change it asked for settle. */
    async ask(question: string) {
      const before = await turns.count();
      await input.fill(question);
      await input.press("Enter");
      await expect(turns).toHaveCount(before + 1);
      await expect(log.locator("[data-live]")).toHaveCount(0);
      const turn = turns.last();
      await expect(turn.locator('[data-act="running"]')).toHaveCount(0);
      await expect(input).toHaveValue("");
      return turn;
    },
    /** Pixels between what is visible and the end of the conversation. */
    gap: () =>
      log.evaluate((box) =>
        Math.round(box.scrollHeight - box.clientHeight - box.scrollTop),
      ),
    /** Holds the next question at the network until `release` is called. */
    async hold() {
      let release!: () => void;
      const held = new Promise<void>((done) => {
        release = done;
      });
      await page.route(
        "**/api/companion/ask",
        async (route) => {
          await held;
          await route.continue().catch(() => undefined);
        },
        { times: 1 },
      );
      return release;
    },
  };
}

/** Nothing but the page column and the transcript may scroll, and nothing may stick out. */
export async function steady(page: Page) {
  const layout = await page.evaluate(() => {
    const main = document.getElementById("main-content");
    return {
      window: [scrollX, scrollY],
      app: document.querySelector(".app")?.scrollTop ?? 0,
      wide: document.documentElement.scrollWidth - innerWidth,
      tall: document.documentElement.scrollHeight - innerHeight,
      column: main ? main.scrollWidth - main.clientWidth : 0,
    };
  });
  expect(layout).toEqual({
    window: [0, 0],
    app: 0,
    wide: 0,
    tall: 0,
    column: 0,
  });
}

export const hash = (page: Page) => new URL(page.url()).hash;

/** Waits for what is moving to stop, so a colour is measured as a person ends up seeing it. */
export const still = (page: Page) =>
  page.waitForFunction(() =>
    document.getAnimations().every(({ effect, playState }) => {
      const target = effect instanceof KeyframeEffect ? effect.target : null;
      return (
        playState !== "running" ||
        effect?.getComputedTiming().iterations === Infinity ||
        !target?.checkVisibility()
      );
    }),
  );

/** Checks everything on screen against the WCAG rules a machine can test. */
export async function accessible(page: Page) {
  await still(page);
  const { violations } = await new AxeBuilder({ page }).analyze();
  expect(
    violations.map(({ id, nodes }) => [id, nodes.map((node) => node.target)]),
  ).toEqual([]);
}
