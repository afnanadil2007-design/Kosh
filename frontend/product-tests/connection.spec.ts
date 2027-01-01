import type { Locator, Page } from "@playwright/test";
import { accessible, chatOn } from "./chat";
import { expect, test } from "./fictional";

/**
 * Permission to use a hosted model. The server has no provider, so nothing here can leave the
 * computer. Only the status it would report, and one route's reply, are simulated.
 */
const ready = {
  available: true,
  status: "ready",
  model: "openai/gpt-oss-120b",
  provider: "Groq",
  iq_bounded_development: true,
  connection: {
    state: "on",
    label: "AI on",
    detail: "Open questions may use the hosted model you approved.",
  },
};
const status = (page: Page, value: object) =>
  page.route("**/api/companion/model-status", (route) =>
    route.fulfill({ json: value }),
  );
const OPEN = "Tell me something thoughtful about patience";

/** Ticks and sends the one form that turns a connection on. */
async function turnOn(page: Page, panel: Locator, name: string) {
  await panel.getByRole("button", { name }).click();
  const form = page.getByRole("dialog");
  const submit = form.getByRole("button", { name });
  await submit.click();
  await expect(form).toContainText("Tick each line once you’ve checked it.");
  for (const box of await form.getByRole("checkbox").all()) await box.check();
  await accessible(page);
  await submit.click();
  await expect(form).toHaveCount(0);
}

test("nothing is marked for sharing until the person agrees to one question", async ({
  page,
  book,
}) => {
  await status(page, { ...ready, synthetic_session_consent: false });
  // The server decides this from its own provider, which is missing here.
  await page.route("**/api/companion/ask", async (route) => {
    const reply = await route.fetch();
    const body = (await reply.text()).replaceAll(
      '"routing":"ai_off"',
      '"routing":"ai_needs_consent"',
    );
    await route.fulfill({ contentType: "application/x-ndjson", body });
  });
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  await expect(chat.panel).toContainText("Local first");
  const sent = (at: number) => chat.requests[at]!.postDataJSON();

  await chat.ask(OPEN);
  expect(sent(0)).toMatchObject({
    use_model: false,
    consent: false,
    confirm_synthetic_cloud_context: false,
  });
  const share = chat.panel.getByRole("button", {
    name: "Share this question and ask again",
  });
  await expect(share).toBeDisabled();
  await chat.panel.getByLabel(/contain only fictional or public/).check();
  await share.click();
  await expect.poll(() => chat.requests.length).toBe(2);
  expect(sent(1)).toMatchObject({
    question: OPEN,
    use_model: true,
    consent: true,
    confirm_synthetic_cloud_context: true,
  });
  await expect(chat.log.locator("[data-live]")).toHaveCount(0);

  // The permission covered that one question.
  await chat.input.fill("And something about courage?");
  await chat.input.press("Enter");
  await expect.poll(() => chat.requests.length).toBe(3);
  expect(sent(2)).toMatchObject({ use_model: false, consent: false });
});

test("the person can ask the model too, once the next question can go", async ({
  page,
  book,
}) => {
  const next = Date.now() / 1000 + 8;
  await status(page, {
    ...ready,
    synthetic_session_consent: true,
    next_question_at: next,
  });
  await page.route("**/api/companion/ask", async (route) => {
    const reply = await route.fetch();
    const body = (await reply.text())
      .replaceAll(/"routing":"ai_\w+"/g, '"routing":"ai_waiting"')
      .replaceAll('"read_as":null', '"read_as":"How much cash do I have?"');
    await route.fulfill({ contentType: "application/x-ndjson", body });
  });
  await page.goto(`${book.origin}/#ai`);
  const chat = chatOn(page);
  await expect(chat.panel).toContainText(/AI in \d+ s/);
  const turn = await chat.ask("How much cash do I have?");
  await expect(turn).toContainText("Read as “How much cash do I have?”");
  expect(chat.requests[0]!.postDataJSON()).toMatchObject({ ask_model: false });

  await expect(
    turn.getByRole("button", { name: /Ask the AI in/ }),
  ).toBeDisabled();
  await turn.getByRole("button", { name: "Ask the AI too" }).click();
  await expect.poll(() => chat.requests.length).toBe(2);
  expect(chat.requests[1]!.postDataJSON()).toMatchObject({
    question: "How much cash do I have?",
    use_model: true,
    ask_model: true,
  });
});

test("a hosted reply that goes missing is checked, never sent twice", async ({
  page,
  book,
}) => {
  await status(page, { ...ready, synthetic_session_consent: true });
  const checks: string[] = [];
  const stops: string[] = [];
  await page.route("**/api/companion/ask", (route) => route.abort());
  await page.route("**/api/companion/ask/*/result?*", (route) => {
    checks.push(new URL(route.request().url()).pathname);
    return route.fulfill({ status: 400, json: { error: "No saved reply." } });
  });
  await page.route("**/api/companion/ask/*/cancel", (route) => {
    stops.push(new URL(route.request().url()).pathname);
    return route.fulfill({ json: { cancelled: true } });
  });
  await page.goto(`${book.origin}/#ai`);
  const chat = chatOn(page);
  await expect(chat.panel).toContainText("AI on");
  await chat.input.fill(OPEN);
  await chat.input.press("Enter");
  const check = chat.panel.getByRole("button", {
    name: "Check for the answer",
  });
  await expect(check).toBeVisible();
  const first = chat.requests[0]!.postDataJSON();
  expect(first).toMatchObject({ use_model: true, consent: true });
  const path = `/api/companion/ask/${first.request_id}`;
  await chat.input.press("Enter");
  await check.click();
  await expect.poll(() => checks.length).toBeGreaterThanOrEqual(2);
  expect(new Set(checks)).toEqual(new Set([`${path}/result`]));
  expect(chat.requests).toHaveLength(1);

  // Choosing local stops it at once and gives the question back.
  await chat.panel.locator(".mode-menu summary").click();
  await chat.panel.getByRole("button", { name: "Local only" }).click();
  await expect.poll(() => stops).toEqual([`${path}/cancel`]);
  await expect(chat.input).toHaveValue(OPEN);
  await page.unroute("**/api/companion/ask");
  await chat.panel.getByRole("button", { name: "Send question" }).click();
  await expect.poll(() => chat.requests.length).toBe(2);
  const second = chat.requests[1]!.postDataJSON();
  expect(second).toMatchObject({ use_model: false, consent: false });
  expect(second.request_id).not.toBe(first.request_id);
});

test.describe("a book of the person’s own", () => {
  test.use({ sample: "beginner" });
  test("never offers to share anything", async ({ page, book }) => {
    await status(page, { ...ready, synthetic_session_consent: true });
    const state = await page.request
      .get(`${book.origin}/api/companion`)
      .then((reply) => reply.json());
    expect(state.sample).toBeFalsy();
    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    await chat.ask(OPEN);
    expect(chat.requests[0]!.postDataJSON()).toMatchObject({
      use_model: false,
      consent: false,
    });
    await expect(chat.panel).not.toContainText("Share this question");
    await expect(chat.panel).not.toContainText("AI on");
    // A working connection that this book can't use mustn't look like one it is using.
    await expect(
      chat.panel.locator('.status-dot[data-tone="good"]'),
    ).toHaveCount(0);
  });
});

test.describe("with stored keys that aren’t turned on", () => {
  test.use({ sample: "connections", viewport: { width: 1366, height: 768 } });

  test("the chat and Settings describe one connection, and nothing looks connected", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    await chat.panel.getByText("Not turned on").click();
    await chat.panel.getByRole("button", { name: /settings/i }).click();
    const ai = page.locator('[data-focus="profile.ai"]');
    const news = page.locator('[data-focus="profile.news"]');
    await expect(ai).toContainText("Not turned on");
    await expect(ai).toContainText("Your key is stored and ready");
    await expect(news).toContainText("Not turned on");
    await expect(page.locator('.status-dot[data-tone="good"]')).toHaveCount(0);
    await expect(page.locator("body")).not.toContainText("stand-in");
    await accessible(page);
  });

  test("Local only and news off outlast the browser's own memory", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#profile`);
    const ai = page.locator('[data-focus="profile.ai"]');
    const news = page.locator('[data-focus="profile.news"]');
    await ai.getByRole("button", { name: "Local only" }).click();
    await expect(ai).toContainText("keep every question on this computer");
    await turnOn(page, news, "Turn on news");
    await news.getByRole("button", { name: "Off", exact: true }).click();
    await expect(news).toContainText("You turned news off");

    // As another browser, another port or a reset book would see it.
    await page.evaluate(() => localStorage.clear());
    await page.reload();
    await expect(ai).toContainText("keep every question on this computer");
    await expect(news).toContainText("Your key is still stored");
    await ai.getByRole("button", { name: "Auto" }).click();
    await expect(ai).toContainText("Not turned on");
  });

  test("AI turned on once in Settings answers, stays on, and can be withdrawn", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#profile`);
    const ai = page.locator('[data-focus="profile.ai"]');
    await ai.getByRole("button", { name: "Local only" }).click();
    await turnOn(page, ai, "Turn on hosted AI");
    await expect(ai).toContainText("AI on");
    await expect(ai.getByRole("button", { name: "Auto" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );

    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    await expect(chat.panel).toContainText("AI on");
    const turn = await chat.ask(OPEN);
    await expect(turn).toContainText("waiting costs nothing");
    expect(chat.requests[0]!.postDataJSON()).toMatchObject({ consent: true });

    // As another browser, or this one after a restart, would see it.
    await page.evaluate(() => localStorage.clear());
    await page.goto(`${book.origin}/#profile`);
    await page.reload();
    await expect(ai).toContainText("AI on");
    await expect(page.locator("body")).not.toContainText("stand-in");
    await accessible(page);
    await ai.getByRole("button", { name: "Withdraw permission" }).click();
    await expect(ai).toContainText("Not turned on");
    await expect(ai.locator('.status-dot[data-tone="good"]')).toHaveCount(0);
  });

  test("news about a real company stays apart from a made-up book", async ({
    page,
    book,
  }) => {
    const portfolio = async () =>
      (await (await page.request.get(`${book.origin}/api/companion`)).json())
        .portfolio;
    const before = await portfolio();
    await page.goto(`${book.origin}/#overview`);
    const brief = page.getByRole("region", { name: "Market brief" });
    await expect(brief).toContainText("so there’s no news about them");
    await brief.getByRole("button", { name: "See news on Infosys" }).click();
    const company = page.getByRole("region", {
      name: "A real company: Infosys",
    });
    await turnOn(page, company, "Turn on news");
    const form = page.getByRole("dialog");
    await company.getByRole("button", { name: "Check Infosys news" }).click();
    await expect(form).toContainText("This book doesn’t hold Infosys.");
    await form.getByRole("button", { name: "Send this request" }).click();
    await expect(company).toContainText(
      "Infosys announces a fictional project",
    );
    await expect(company).toContainText("via Marketaux");
    // The permission stays, so the next check needs no new form.
    await expect(
      company.getByRole("button", { name: "Check Infosys news" }),
    ).toBeVisible();
    await expect(
      page.getByRole("region", { name: "News about what you hold" }),
    ).not.toContainText("fictional project");

    await page.goto(`${book.origin}/#overview`);
    await expect(brief).toContainText("Infosys, a real listed company");
    await expect(brief).toContainText("Not part of this book.");
    expect(await portfolio()).toEqual(before);
  });
});

test.describe("a first run with both keys stored", () => {
  test.use({ sample: "first-run", viewport: { width: 1366, height: 768 } });

  test("goes from the welcome page to a hosted answer and real news", async ({
    page,
    book,
  }) => {
    await page.goto(book.origin);
    await page.getByRole("button", { name: /^Look around a sample/ }).click();
    await page.getByRole("link", { name: "Settings" }).click();
    const ai = page.locator('[data-focus="profile.ai"]');
    const news = page.locator('[data-focus="profile.news"]');
    await turnOn(page, ai, "Turn on hosted AI");
    await expect(ai).toContainText("AI on");
    await turnOn(page, news, "Turn on news");
    await expect(news).toContainText("Ready");

    await page.getByRole("link", { name: "Overview", exact: true }).click();
    const chat = chatOn(page);
    await chat.open();
    await expect(await chat.ask(OPEN)).toContainText("waiting costs nothing");
    // A figure is still worked out here and never sent.
    await expect(await chat.ask("what if equity drops 20%")).toContainText(
      "Answered on this computer",
    );

    await page.goto(`${book.origin}/#profile`);
    await news.getByRole("button", { name: "Open news and research" }).click();
    // This sample holds Infosys, so its news belongs to the book.
    const held = page.getByRole("region", { name: "News about what you hold" });
    await held.getByRole("button", { name: "Check for news" }).click();
    await page
      .getByRole("dialog")
      .getByRole("button", { name: "Send this request" })
      .click();
    await expect(held).toContainText("Infosys announces a fictional project");
  });
});
