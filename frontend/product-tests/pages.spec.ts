import type { Page } from "@playwright/test";
import { accessible, chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

const pages = [
  "overview",
  "scenario",
  "lab",
  "journal",
  "sources",
  "profile",
  "paper",
];
const sizes = [
  [1440, 900],
  [1366, 768],
  [1024, 768],
  [720, 450], // 1440×900 at 200% zoom
  [390, 844],
  [360, 800],
  [320, 640],
] as const;

/** Text or controls cut off by their own box, and controls that lie on top of each other. */
const faults = (page: Page) =>
  page.evaluate(() => {
    const seen = (node: Element) => {
      const box = node.getBoundingClientRect();
      return (
        box.width > 1 &&
        box.height > 1 &&
        node.checkVisibility({
          visibilityProperty: true,
          opacityProperty: true,
        })
      );
    };
    const name = (node: Element) =>
      `${node.tagName.toLowerCase()}.${node.className} “${(node.textContent ?? "").trim().slice(0, 40)}”`;
    const found: string[] = [];
    const controls = [
      ...document.querySelectorAll("button, a[href], input, select, summary"),
    ].filter(
      (node) => seen(node) && !node.closest(".sr-only, .table-wrap, svg"),
    );
    for (const node of controls) {
      const box = node.getBoundingClientRect();
      if (box.left < -1 || box.right > innerWidth + 1)
        found.push(`off screen: ${name(node)}`);
      if (
        node.matches("button, summary") &&
        node.scrollWidth > node.clientWidth + 1 &&
        getComputedStyle(node).textOverflow !== "ellipsis" &&
        getComputedStyle(node).overflowX !== "visible"
      )
        found.push(`cut off: ${name(node)}`);
    }
    for (const node of document.querySelectorAll(
      "h1, h2, h3, p, dd, dt, label, td",
    ))
      if (
        seen(node) &&
        !node.closest(".sr-only") &&
        node.scrollWidth > node.clientWidth + 2 &&
        getComputedStyle(node).display !== "inline" &&
        getComputedStyle(node).textOverflow !== "ellipsis"
      )
        found.push(`too wide: ${name(node)}`);
    return found;
  });

for (const sample of ["regular", "beginner"] as const)
  test.describe(`the ${sample} book`, () => {
    test.use({ sample });
    test("every page fits every window, with the chat open where it docks", async ({
      page,
      book,
    }) => {
      test.setTimeout(150_000);
      await page.emulateMedia({ reducedMotion: "reduce" });
      await page.goto(`${book.origin}/#overview`);
      const chat = chatOn(page);
      for (const [width, height] of sizes) {
        await page.setViewportSize({ width, height });
        for (const id of pages) {
          await page.goto(`${book.origin}/#${id}`);
          await expect(page.locator(`[data-route="${id}"]`)).toBeVisible();
          await expect(page.locator("h1")).toBeVisible();
          await steady(page);
          expect.soft(await faults(page), `${id} at ${width}`).toEqual([]);
        }
        if (width < 1024) continue;
        await chat.open();
        for (const id of pages) {
          await page.evaluate((next) => (location.hash = next), id);
          await expect(page.locator(`[data-route="${id}"]`)).toBeVisible();
          await steady(page);
          expect
            .soft(await faults(page), `${id} beside the chat at ${width}`)
            .toEqual([]);
        }
        await chat.panel
          .getByRole("button", { name: "Close Ask Kosh" })
          .click();
      }
    });
  });

for (const colorScheme of ["dark", "light"] as const)
  test(`no page has an accessibility violation in ${colorScheme}`, async ({
    page,
    book,
  }) => {
    test.setTimeout(120_000);
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    for (const width of [1366, 390]) {
      await page.setViewportSize({ width, height: 800 });
      for (const id of pages) {
        await page.goto(`${book.origin}/#${id}`);
        await expect(page.locator(`[data-route="${id}"]`)).toBeVisible();
        await accessible(page);
      }
    }
    await page.goto(`${book.origin}/#overview`);
    for (const view of ["Mix", "Bars", "Table"]) {
      await page.getByRole("button", { name: view, exact: true }).click();
      await accessible(page);
    }
    await page.goto(`${book.origin}/#scenario`);
    for (const view of ["Mix", "Goal path", "Price change"]) {
      await page.getByRole("button", { name: view, exact: true }).click();
      await accessible(page);
    }
  });

test("a holding picked on Overview stays picked in every view and in the chat", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const state = await page.request
    .get(`${book.origin}/api/companion`)
    .then((reply) => reply.json());
  const rows: { instrument: string; share_pct: string }[] = state.allocation;
  const panel = page.locator('[data-focus="overview.allocation"]');
  await expect(panel.locator("[data-entity]")).toHaveCount(rows.length);
  const shares = rows.map((row) => Number(row.share_pct)).sort((a, b) => b - a);
  // Each band of the beam is as thick as its share, and so is each part of the narrow strip.
  const beam = await panel.locator(".prism").evaluate((box) => ({
    whole: box.querySelector(".prism-beam")!.getBoundingClientRect().height,
    parts: [...box.querySelectorAll("i")].map(
      (part) => part.getBoundingClientRect().height,
    ),
  }));
  expect(beam.parts).toHaveLength(shares.length);
  beam.parts.forEach((part, at) =>
    expect(Math.abs(part / beam.whole - shares[at]! / 100)).toBeLessThan(0.02),
  );
  const window = page.viewportSize()!;
  await page.setViewportSize({ width: 700, height: 900 });
  await expect(panel.locator(".prism")).toBeHidden();
  const strip = await panel.locator(".strip").evaluate((box) => ({
    whole: box.getBoundingClientRect().width,
    parts: [...box.children].map((part) => part.getBoundingClientRect().width),
  }));
  strip.parts.forEach((part, at) =>
    // Gaps between the parts take a few pixels.
    expect(Math.abs(part / strip.whole - shares[at]! / 100)).toBeLessThan(0.02),
  );
  await page.setViewportSize(window);
  const first = panel.locator("[data-entity]").first();
  const entity = await first.getAttribute("data-entity");
  await first.getByRole("button").click();
  for (const view of ["Bars", "Table", "Mix"]) {
    await panel.getByRole("button", { name: view, exact: true }).click();
    await expect(
      panel.locator(`[data-entity="${entity}"] button`).first(),
    ).toHaveAttribute("aria-pressed", "true");
  }
  const chat = chatOn(page);
  await chat.open();
  await expect(chat.panel.locator(".context-chip")).toBeVisible();
  await chat.panel.getByRole("button", { name: /^Stop looking at/ }).click();
  await expect(
    panel.locator(`[data-entity="${entity}"] button`).first(),
  ).toHaveAttribute("aria-pressed", "false");
});

test("a check can be put away and found again", async ({ page, book }) => {
  await page.goto(`${book.origin}/#overview`);
  const checks = page.getByRole("region", { name: "Worth checking" });
  const title = await checks.getByRole("heading", { level: 3 }).innerText();
  await checks.getByRole("button", { name: /^See all/ }).click();
  const dialog = page.getByRole("dialog");
  const item = dialog.locator("article").filter({ hasText: title });
  await accessible(page);
  await item.getByRole("button", { name: "Dismiss" }).click();
  await dialog.getByText(/^Already looked at/).click();
  await expect(item.getByRole("button", { name: "Reopen" })).toBeVisible();
  await page.keyboard.press("Escape");
  await page.reload();
  await expect(checks).toBeVisible();
  await expect(checks).not.toContainText(title);
});

test.describe("by touch", () => {
  test.use({ hasTouch: true, viewport: { width: 390, height: 844 } });
  test("a date on the goal path is picked by tap, drag and key, and follows into the chat", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#scenario`);
    await page.getByRole("button", { name: "Goal path", exact: true }).click();
    const plot = page.locator(".path svg");
    const readout = page.locator(".chart-readout span").first();
    await plot.scrollIntoViewIfNeeded();
    const box = (await plot.boundingBox())!;
    const y = box.y + box.height * 0.45;
    const year = async () => Number((await readout.innerText()).slice(-4));
    await expect(readout).toHaveText(/\d{4}$/);
    await page.touchscreen.tap(box.x + box.width * 0.3, y);
    const early = await year();
    await page.touchscreen.tap(box.x + box.width * 0.8, y);
    expect(await year()).toBeGreaterThan(early);
    await plot.focus();
    await page.keyboard.press("Home");
    const first = await readout.innerText();
    await page.keyboard.press("ArrowRight");
    await expect(readout).not.toHaveText(first);
    await page.keyboard.press("End");
    await expect(readout).toHaveText("27 Oct 2034");
    expect(hash(page)).toBe("#scenario");
  });
});

test.describe("a book with two confirmed closes", () => {
  test.use({ sample: "performance" });
  test("a gain is kept apart from money that was added", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#overview`);
    await expect(page.locator(".position")).toContainText(/4\.50?%/);
    const chat = chatOn(page);
    await chat.open();
    const turn = await chat.ask("How is my portfolio performing?");
    await expect(turn).toContainText(/4\.50?%/);
    await expect(turn).toContainText("3,500");
    await expect(turn).toContainText("15,000");
  });
});

test("a name in a table stays readable on a phone", async ({ page, book }) => {
  await page.setViewportSize({ width: 360, height: 800 });
  for (const route of ["overview", "scenario", "sources"]) {
    await page.goto(`${book.origin}/#${route}`);
    await expect(page.locator("#main-content")).toHaveAttribute(
      "data-route",
      route,
    );
    await page.evaluate(() => {
      for (const item of document.querySelectorAll("details")) item.open = true;
    });
    const table = page.getByRole("button", { name: "Table", exact: true });
    if (await table.count()) await table.first().click();
    await expect(page.locator("main th[scope=row]").first()).toBeVisible();
    const squeezed = await page
      .locator("main th[scope=row]")
      .evaluateAll((cells) =>
        cells
          .filter((cell) => cell.clientWidth && cell.clientWidth < 72)
          .map((cell) => `${cell.textContent} ${cell.clientWidth}px`),
      );
    expect(squeezed, route).toEqual([]);
  }
});

test("bars keep their colours in high contrast mode", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#scenario`);
  const bar = page.locator("#main-content .strip > span").first();
  const colour = () =>
    bar.evaluate((node) => getComputedStyle(node).backgroundColor);
  await expect(bar).toBeVisible();
  const usual = await colour();
  await page.emulateMedia({ forcedColors: "active" });
  expect(
    await page.evaluate(() => matchMedia("(forced-colors: active)").matches),
  ).toBe(true);
  expect(await colour()).toBe(usual);
});
