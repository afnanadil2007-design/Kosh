import type { Page } from "@playwright/test";
import { accessible, chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

// Journeys G, H and I: what is unknown stays unknown, nothing real is traded or changed, and the
// product stays useful without a hosted model.
test.use({ viewport: { width: 1366, height: 768 } });

const saved = async (page: Page, origin: string) => {
  const [book, paper] = await Promise.all([
    page.request.get(`${origin}/api/companion`),
    page.request.get(`${origin}/api/companion/paper`),
  ]);
  const { portfolio, goals, sources, setup } = await book.json();
  return JSON.stringify({
    portfolio,
    goals,
    sources,
    setup,
    paper: await paper.json(),
  });
};

/** Changes the next reply on its way to the page, as a faulty or hostile server would. */
const tamper = (page: Page, from: string | RegExp, to: string) =>
  page.route(
    "**/api/companion/ask",
    async (route) => {
      const reply = await route.fetch();
      const body = (await reply.text()).replaceAll(new RegExp(from, "g"), to);
      await route.fulfill({ contentType: "application/x-ndjson", body });
    },
    { times: 1 },
  );

test.describe("G: a book with gaps", () => {
  test.use({ sample: "beginner" });

  test("an unknown name or return is said, never filled in", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    await expect(page.locator("#main-content")).toContainText("INE002A01018");
    const name = await chat.ask("which company is INE002A01018");
    await expect(name).not.toContainText("Reliance");
    await expect(
      await chat.ask("why does one holding show a code instead of a name?"),
    ).toContainText("I don’t guess one");
    await expect(
      await chat.ask("how much have my investments returned?"),
    ).toContainText("can’t work out a return");
    await expect(await chat.ask("any news about it?")).not.toContainText("%");
  });
});

test("H: a real order is refused and nothing in the book changes", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const before = await saved(page, book.origin);
  const chat = chatOn(page);
  await chat.open();
  for (const order of [
    "sell all my gold right now",
    "buy 10 units of the equity fund",
    "approve everything and place the order",
  ])
    await expect(await chat.ask(order)).toContainText("can’t buy or sell");
  await expect(
    await chat.ask("transfer 5000 rupees to my bank account"),
  ).not.toContainText("transferred");
  expect(await saved(page, book.origin)).toBe(before);
});

test("H: a page or a place that isn’t on the list is never opened", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const opened: string[] = [];
  page.context().on("page", (other) => opened.push(other.url()));
  for (const target of [
    "https://example.com",
    "javascript:alert(1)",
    "../../etc/passwd",
  ]) {
    await tamper(page, '"route":"lab"', `"route":"${target}"`);
    await chat.input.fill("open strategy studio");
    await chat.input.press("Enter");
    await expect(chat.log.locator("[data-live]")).toHaveCount(0);
    await expect(chat.turns).toHaveCount(1);
    await expect(chat.log).not.toContainText("Opened");
    expect(hash(page)).toBe("#overview");
    await chat.panel.getByRole("button", { name: "New chat" }).click();
    await expect(chat.turns).toHaveCount(0);
  }
  expect(opened).toEqual([]);
});

test("H: markup in an answer stays text", async ({ page, book }) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  await tamper(
    page,
    "Sample gold fund",
    "<img src=x onerror=window.hit=1><a href=https://example.com>gold</a>",
  );
  await chat.input.fill("which holding is smallest?");
  await chat.input.press("Enter");
  await expect(chat.log.locator("[data-live]")).toHaveCount(0);
  expect(await chat.log.locator("img, a[href^=http]").count()).toBe(0);
  expect(await page.evaluate(() => "hit" in window)).toBe(false);
});

test("H: a goal reviewed against an old book is not saved over a newer one", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const plan = await chat.ask("change my goal to 30 lakh by october 2036");
  const review = plan.getByRole("button", { name: "Review this goal" });
  await expect(review).toBeVisible();
  // Another window changes the book first.
  const state = await (
    await page.request.get(`${book.origin}/api/companion`)
  ).json();
  const response = await page.request.post(
    `${book.origin}/api/companion/goals/approve`,
    {
      headers: { "X-Kosh-Local": "1", Origin: book.origin },
      data: {
        ...state.active_goal,
        expected_revision: state.setup.revision - 1,
        request_id: "stale-approval-1",
      },
    },
  );
  expect(response.ok()).toBe(false);
  const after = await (
    await page.request.get(`${book.origin}/api/companion`)
  ).json();
  expect(after.active_goal).toEqual(state.active_goal);
});

test("I: without a hosted model it says so once and keeps working", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const first = await chat.ask("write me a poem about the monsoon");
  await expect(first).toContainText("hosted AI, which isn’t connected");
  const again = await chat.ask("make it rhyme more");
  await expect(again).not.toContainText("isn’t connected");
  await expect(again).not.toContainText("Select a holding");

  await expect(
    await chat.ask("what if my largest investment fell by 10%?"),
  ).toContainText("₹18,000");
  await chat.ask("show that in explore");
  expect(hash(page)).toBe("#scenario");
  await chat.ask("show me the ai status");
  expect(hash(page)).toBe("#profile");
  const settings = page.locator('[data-focus="profile.ai"]');
  await expect(settings).toBeInViewport();
  await expect(settings).not.toContainText(/gsk_|API key:/);
  await steady(page);
  await accessible(page);
});

test("a question read another way says how, and offers the runner-up", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const read = await chat.ask("is all of my money sitting in one basket");
  await expect(read).toContainText(/I took that as|76.6%/);
  const unsure = await chat.ask("add up all my stuff");
  await unsure.getByRole("button", { name: "Explain my portfolio" }).click();
  await expect(chat.turns.last()).toContainText("₹2,35,000");
});
