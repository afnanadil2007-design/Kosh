import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import type { State } from "../src/shared/types";
import { chatOn, still } from "./chat";
import { expect, test } from "./fictional";

const main = "#main-content";
const phone = { width: 390, height: 844 };

/** Setup as a person moves through it, with the server's own record to check it against. */
function setupOn(page: Page, origin: string) {
  const press = (name: string) =>
    page.getByRole("button", { name, exact: true }).click();
  return {
    press,
    choose: (name: string) =>
      page.getByRole("radio", { name: new RegExp(`^${name}`) }).check(),
    /** Every screen names itself, takes the focus and fits. */
    async on(heading: string) {
      const title = page.getByRole("heading", { level: 1, name: heading });
      await expect(title).toBeFocused();
      await expect(title).toBeInViewport();
      expect(
        await page.evaluate(() => {
          const area = document.querySelector(".setup-page")!;
          return [
            document.documentElement.scrollWidth - innerWidth,
            document.documentElement.scrollHeight - innerHeight,
            area.scrollWidth - area.clientWidth,
          ];
        }),
      ).toEqual([0, 0, 0]);
      // The form scrolls under the footer, so nothing may show through it.
      const foot = page.locator(".setup-foot");
      if (await foot.count())
        expect(
          await foot.evaluate((node) => getComputedStyle(node).backgroundColor),
        ).toMatch(/^rgb\(/);
      await still(page);
      expect(
        (await new AxeBuilder({ page }).analyze()).violations.map((v) => v.id),
      ).toEqual([]);
    },
    saved: () => expect(page.locator(".setup-foot")).toContainText("Saved"),
    read: async (): Promise<State> =>
      (await page.request.get(`${origin}/api/companion`)).json(),
    async start() {
      await page.goto(origin);
      await page.getByRole("button", { name: /^Set up my book/ }).click();
    },
  };
}

test.use({ fixedDay: true, sample: "empty" });

test("the two ways to start are easy to tell apart at every size", async ({
  page,
  book,
}) => {
  await page.goto(book.origin);
  const own = page.getByRole("button", { name: /^Set up my book/ });
  const sample = page.getByRole("button", { name: /^Look around a sample/ });
  await expect(own).toBeVisible();
  for (const width of [1440, 768, 390, 320]) {
    await page.setViewportSize({ width, height: width < 500 ? 844 : 900 });
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      const [a, b] = [
        (await own.boundingBox())!,
        (await sample.boundingBox())!,
      ];
      expect.soft(b.y - a.y - a.height).toBeGreaterThanOrEqual(12);
      expect.soft(Math.min(a.height, b.height)).toBeGreaterThanOrEqual(44);
      expect.soft(b.x + b.width).toBeLessThanOrEqual(width);
      expect
        .soft(
          await page.evaluate(
            () => document.documentElement.scrollWidth - innerWidth,
          ),
        )
        .toBe(0);
      const scan = await new AxeBuilder({ page }).analyze();
      expect.soft(scan.violations.map((v) => v.id)).toEqual([]);
    }
  }
  // Trying the made-up example changes the example and nothing else.
  await page.getByRole("button", { name: "If Fund A fell 10%" }).click();
  await expect(page.locator(main)).toContainText("₹94");

  await sample.click();
  await expect(
    page.getByRole("heading", { level: 1, name: "Overview" }),
  ).toBeVisible();
  const state = await setupOn(page, book.origin).read();
  expect(state.sample && state.setup.complete).toBe(true);
  expect(state.active_goal).toBeNull();
  expect(Number(state.portfolio.equity.value)).toBe(235000);
});

test("someone with nothing to add can still finish, and is shown what they came for", async ({
  page,
  book,
}) => {
  await page.setViewportSize(phone);
  await page.emulateMedia({ colorScheme: "dark", reducedMotion: "reduce" });
  const setup = setupOn(page, book.origin);
  await setup.start();
  await setup.on("How much should Kosh explain?");
  await setup.choose("Show me the workings");
  await setup.press("Continue");
  await setup.on("What do you own?");
  await setup.press("Skip for now");
  await setup.on("What brings you here?");
  await setup.choose("Learning about strategies");
  await setup.saved();

  // A reload comes back to the same question with the same answer.
  await page.reload();
  await setup.on("What brings you here?");
  await expect(
    page.getByRole("radio", { name: "Learning about strategies" }),
  ).toBeChecked();

  // The browser's own Back is a step back, and it loses nothing.
  await setup.press("Continue");
  await setup.on("A few preferences");
  await page.goBack();
  await setup.on("What brings you here?");
  await page.goForward();
  await setup.on("A few preferences");
  await setup.press("Continue");
  await setup.on("Check your answers");
  await expect(page.locator(main)).toContainText("None yet");
  await expect(page.locator(main)).toContainText("Learning about strategies");
  await expect(page.getByRole("button", { name: "Set a goal" })).toHaveCount(0);
  await setup.press("Open my book");

  const overview = page.getByRole("heading", { level: 1, name: "Overview" });
  await expect(overview).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Open Strategy Studio" }),
  ).toBeVisible();
  const state = await setup.read();
  expect(state.setup.mode).toBe("empty");
  expect(state.setup.profile.depth).toBe("detailed");
  expect(state.active_goal).toBeNull();
  expect(state.portfolio.cash.value).toBeNull();

  // Setup is over, so Back must not reopen its screens.
  await page.goBack();
  await expect(page.locator(".setup")).toHaveCount(0);

  // With nothing recorded, the assistant points at what is there instead of a missing chart.
  await page.goto(`${book.origin}/#overview`);
  await page.setViewportSize({ width: 1366, height: 768 });
  const chat = chatOn(page);
  await chat.open();
  const help = await chat.ask("what can i do here?");
  await expect(help).toContainText("Nothing is recorded yet");
  await expect(help.locator('[data-act="done"]')).toHaveCount(1);
  await help.getByRole("button", { name: "Add a balance" }).click();
  await expect(page.getByLabel("ISIN", { exact: true })).toBeVisible();
  expect(new URL(page.url()).hash).toBe("#sources");
});

test("a typed holding counts only after it is checked, and can start a goal", async ({
  page,
  book,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  const setup = setupOn(page, book.origin);
  await setup.start();
  await setup.press("Continue");
  await page.getByLabel("ISIN", { exact: true }).fill("INE009A01021");
  await page.getByLabel("Units").fill("2");
  await page.getByLabel("Price per unit").fill("1500");
  await setup.press("Check these records");
  await expect(
    page.getByRole("heading", { name: "Check before saving" }),
  ).toBeFocused();
  // Made-up and real records never mix, so the sample is no longer on offer.
  await expect(page.getByText("Nothing to hand?")).toHaveCount(0);
  expect((await setup.read()).portfolio.approved_entries).toBe(0);

  // Leaving at this point keeps the preview, still uncounted.
  await page.reload();
  await setup.on("What do you own?");
  await setup.press("Check them");
  await page.getByLabel(/^I’ve checked these/).check();
  await setup.press("Save to my book");
  await setup.on("Here’s what Kosh can see");
  await expect(page.locator(main)).toContainText("₹3,000");
  await expect(page.locator(main)).toContainText("Cash");
  const state = await setup.read();
  expect(state.portfolio.approved_entries).toBe(1);
  expect(state.portfolio.cash.value).toBeNull();
  expect(Number(state.portfolio.known_subtotal.value)).toBe(3000);

  await setup.press("Continue");
  await setup.choose("Education");
  await setup.press("Continue");
  await setup.choose("Every month");
  await page.getByLabel("How much a month?").fill("1000");
  await setup.press("Continue");
  await setup.on("Check your answers");
  await expect(page.locator(main)).toContainText("Adding ₹1,000 a month");

  // Changing one answer leads straight back here, not through every step again.
  await setup.press("Change purpose");
  await setup.on("What brings you here?");
  await setup.choose("A home");
  await setup.press("Back to your answers");
  await setup.on("Check your answers");
  await expect(page.locator(main)).toContainText("A home");

  await setup.press("Set a goal");
  await setup.on("Set a goal");
  await expect(page.getByLabel("What is it for?")).toHaveValue("A home");
  await expect(page.getByLabel("Added each month")).toHaveValue("1000");
  // Going on without the answers names the first one that is missing.
  await setup.press("Set this goal");
  await expect(page.getByLabel("How much do you need?")).toBeFocused();
  await page.getByLabel("How much do you need?").fill("50000");
  await setup.press("3 years");
  await setup.press("Set this goal");
  await expect(page.locator(main)).toContainText("Tick at least one holding");
  await page.getByRole("checkbox", { name: /Infosys/ }).check();
  // 3,000 now and 1,000 a month for 36 months.
  await expect(page.locator(".goal-result .hero")).toHaveText("₹39,000");
  await expect(page.locator(".goal-result")).toContainText("₹11,000 short");
  await page.getByLabel("Units of Infosys").fill("3");
  await expect(page.locator(main)).toContainText("You hold 2");
  await page.getByLabel("Units of Infosys").fill("2");
  await expect(page.locator(".goal-result .hero")).toHaveText("₹39,000");
  await setup.press("Set this goal");
  await expect(
    page.getByRole("heading", { level: 1, name: "Overview" }),
  ).toBeVisible();
  const goal = (await setup.read()).active_goal!;
  expect([goal.title, goal.target, goal.monthly].map(String)).toEqual([
    "A home",
    "50000",
    "1000",
  ]);
});

test("made-up records walk through the whole of setup, and their goal can be changed later", async ({
  page,
  book,
}) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  const setup = setupOn(page, book.origin);
  await setup.start();
  await setup.press("Continue");
  await page.getByText("Nothing to hand?").click();
  await page
    .getByRole("button", { name: /^Someone who invests monthly/ })
    .click();
  await setup.on("Here’s what Kosh can see");
  await expect(page.locator(main)).toContainText("₹15,000 added 4 times");
  await setup.choose("Yes");
  await setup.press("Continue");
  await setup.press("Continue");
  await expect(page.getByLabel("How much a month?")).toHaveValue("15000");
  await setup.press("Continue");
  await setup.on("Check your answers");
  await setup.press("Look at this goal");
  await setup.on("Set a goal");
  await expect(page.locator(".goal-result .hero")).toHaveText("₹15,90,000");
  await setup.press("Set this goal");
  await expect(page.locator(main)).toContainText(
    "Tick the box about older prices",
  );
  await page
    .getByLabel(/^The last price for Sample equity fund|^The last price for/)
    .check();
  await setup.press("Set this goal");
  await expect(
    page.getByRole("heading", { level: 1, name: "Overview" }),
  ).toBeVisible();

  // Changing it shows only what differs, and saves nothing until it is confirmed.
  await setup.press("Edit goal");
  const dialog = page.getByRole("dialog", { name: "Change your goal" });
  await dialog.getByLabel("Added each month").fill("20000");
  await expect(dialog.locator(".goal-result .hero")).toHaveText("₹20,60,000");
  const changed = dialog.getByRole("table").last().getByRole("row");
  await expect(changed).toHaveCount(2);
  await expect(changed.last()).toContainText("₹15,000");
  await expect(changed.last()).toContainText("₹20,000");
  expect((await setup.read()).active_goal?.monthly).toBe("15000");
  const scan = await new AxeBuilder({ page }).analyze();
  expect(scan.violations.map((v) => v.id)).toEqual([]);
  await dialog.getByLabel(/^The last price for/).check();
  // The change is saved, but the reply never arrives. Trying again must not save it twice.
  await page.route(
    "**/api/companion/goals/approve",
    async (route) => {
      await route.fetch();
      await route.abort();
    },
    { times: 1 },
  );
  await dialog.getByRole("button", { name: "Use this plan" }).click();
  await expect(dialog.getByRole("alert")).toBeVisible();
  const plans = (await setup.read()).goals.length;
  await dialog.getByRole("button", { name: "Use this plan" }).click();
  await expect(dialog).toHaveCount(0);
  await expect
    .poll(async () => (await setup.read()).active_goal?.monthly)
    .toBe("20000");
  expect((await setup.read()).goals).toHaveLength(plans);
});

test("answers changed in another window are not overwritten without a word", async ({
  page,
  book,
  context,
}) => {
  const here = setupOn(page, book.origin);
  await here.start();
  await here.press("Continue");
  await here.press("Skip for now");
  await here.on("What brings you here?");

  const other = await context.newPage();
  const there = setupOn(other, book.origin);
  await other.goto(book.origin);
  await there.choose("Retirement");
  await there.saved();
  await there.press("Continue");
  await there.on("A few preferences");

  await here.choose("Education");
  const foot = page.locator(".setup-foot");
  await expect(foot.getByRole("alert")).toContainText("changed");
  await expect(page.getByRole("radio", { name: "Education" })).toBeChecked();
  await foot
    .getByRole("button", { name: "load the answers saved there" })
    .click();
  await expect(page.getByRole("radio", { name: "Retirement" })).toBeChecked();
  await here.press("Continue");
  await here.on("A few preferences");
  expect((await here.read()).setup.profile.purpose).toBe("retirement");
});
