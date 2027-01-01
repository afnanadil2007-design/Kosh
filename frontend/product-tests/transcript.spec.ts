import AxeBuilder from "@axe-core/playwright";
import { chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

const questions = [
  "How is my portfolio doing?",
  "What is my largest investment?",
  "What if it fell by 10%?",
  "Give me a simple example",
  "What is a drawdown?",
];

for (const size of [
  { width: 1440, height: 900 },
  { width: 1366, height: 768 },
  { width: 1024, height: 768 },
])
  test(`answers stay in view without scrolling at ${size.width}×${size.height}`, async ({
    page,
    book,
  }) => {
    await page.setViewportSize(size);
    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    for (const question of questions) {
      const turn = await chat.ask(question);
      await expect.poll(chat.gap).toBeLessThanOrEqual(24);
      await expect(turn.locator(".turn-foot")).toBeInViewport();
      await expect(chat.input).toBeInViewport({ ratio: 1 });
      await expect(chat.input).toBeFocused();
      await steady(page);
    }
    // A narrower panel makes everything taller. The end still stays in view.
    const edge = chat.panel.getByRole("separator", { name: "Assistant width" });
    await edge.press("ArrowRight");
    await edge.press("ArrowRight");
    await expect.poll(chat.gap).toBeLessThanOrEqual(24);
    await page.setViewportSize({ width: size.width, height: 640 });
    await expect.poll(chat.gap).toBeLessThanOrEqual(24);
    await expect(chat.input).toBeInViewport({ ratio: 1 });
  });

// The owner had to scroll to read ordinary answers. On a common laptop each one now fits whole.
for (const [sample, prompts] of [
  [
    "beginner",
    [
      "what can i do here?",
      "What if the larger investment fell by 10%?",
      "Which holding is smallest?",
      "give me an example scenario",
      "show both cases",
      "How is my portfolio doing?",
    ],
  ],
  [
    "regular",
    [
      "What if my largest investment fell by 10%?",
      "What if I add ₹5,000 a month?",
      "How is my goal doing?",
    ],
  ],
] as const)
  test.describe(`a ${sample} book`, () => {
    // Prices more than four days old add a line to the card, so the sample's age is fixed.
    test.use({
      sample,
      fixedDay: true,
      viewport: { width: 1366, height: 768 },
    });
    test("ordinary answers fit the docked panel whole", async ({
      page,
      book,
    }) => {
      await page.goto(`${book.origin}/#overview`);
      const chat = chatOn(page);
      await chat.open();
      for (const prompt of prompts) {
        const turn = await chat.ask(prompt);
        await expect.poll(chat.gap).toBeLessThanOrEqual(24);
        await expect(turn, prompt).toBeInViewport({ ratio: 1 });
      }
    });
  });

test("scrolling up stops following until the person returns", async ({
  page,
  book,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  for (const question of questions) await chat.ask(question);
  const jump = chat.panel.getByRole("button", { name: "Jump to latest" });
  await expect(jump).toHaveCount(0);

  const release = await chat.hold();
  await chat.input.fill("What is my smallest investment?");
  await chat.input.press("Enter");
  // The question appears at once, before any reply.
  await expect(chat.log.locator("[data-live] h3")).toBeInViewport();
  await expect(chat.input).toHaveValue("");
  await chat.log.hover();
  await page.mouse.wheel(0, -4000);
  await expect(jump).toBeVisible();
  const reading = await chat.log.evaluate((box) => box.scrollTop);
  release();
  await expect(chat.turns).toHaveCount(questions.length + 1);
  await expect(chat.log.locator("[data-live]")).toHaveCount(0);
  expect(await chat.log.evaluate((box) => box.scrollTop)).toBe(reading);

  await jump.click();
  await expect.poll(chat.gap).toBeLessThanOrEqual(24);
  await expect(jump).toHaveCount(0);
  await chat.ask("How is my portfolio doing?");
  await expect.poll(chat.gap).toBeLessThanOrEqual(24);
});

test("docking, expanding and navigating keep one running question", async ({
  page,
  book,
}) => {
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const release = await chat.hold();
  const question = "What if my largest investment fell by 10%?";
  await chat.input.fill(question);
  await chat.input.press("Enter");
  await chat.input.press("Enter"); // An impatient second press must not ask twice.
  await expect(chat.log.locator("[data-live]")).toBeVisible();

  await chat.panel.getByRole("button", { name: "Open full view" }).click();
  await expect(chat.panel).toHaveAttribute("data-mode", "full");
  await expect(chat.log.locator("[data-live]")).toBeVisible();
  await chat.input.fill("an unfinished thought");
  await chat.panel
    .getByRole("button", { name: "Dock beside the page" })
    .click();
  await page.getByRole("link", { name: "Sources" }).click();
  await chat.panel.getByRole("button", { name: "Close Ask Kosh" }).click();
  await expect(chat.panel).toBeHidden();
  release();
  await chat.open();
  await expect(chat.turns).toHaveCount(1);
  await expect(chat.turns).toContainText("₹18,000");
  await expect(chat.input).toHaveValue("an unfinished thought");
  expect(chat.requests).toHaveLength(1);
  expect(hash(page)).toBe("#sources");
});

test("a stopped question does nothing, even if its reply arrives late", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const release = await chat.hold();
  await chat.input.fill("take me to explore");
  await chat.input.press("Enter");
  await chat.panel.getByRole("button", { name: "Stop request" }).click();
  await expect(chat.input).toHaveValue("take me to explore");
  await expect(chat.log.locator("[data-live]")).toHaveCount(0);
  release();
  await page.waitForTimeout(500);
  await expect(chat.turns).toHaveCount(0);
  expect(hash(page)).toBe("#overview");
  expect(
    await (
      await page.request.get(`${book.origin}/api/companion/answers`)
    ).json(),
  ).toEqual([]);
});

test("the assistant yields when the person navigates first", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const release = await chat.hold();
  await chat.input.fill("open strategy studio");
  await chat.input.press("Enter");
  await expect(chat.log.locator("[data-live]")).toBeVisible();
  await page.getByRole("link", { name: "Sources" }).click();
  release();
  const offer = chat.panel.getByRole("button", {
    name: "Open Strategy Studio",
  });
  await expect(offer).toBeVisible();
  expect(hash(page)).toBe("#sources");
  await offer.click();
  await expect(chat.turns.last()).toContainText("Opened Strategy Studio");
  expect(hash(page)).toBe("#lab");
});

test("a lost reply is recovered, and a failed one is retried as the same question", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  // The answer is saved, but its last frame never arrives.
  await page.route(
    "**/api/companion/ask",
    async (route) => {
      const reply = await route.fetch();
      const frames = (await reply.text()).trim().split("\n");
      expect(JSON.parse(frames.at(-1)!).type).toBe("completed");
      await route.fulfill({
        contentType: "application/x-ndjson",
        body: `${frames.slice(0, -1).join("\n")}\n`,
      });
    },
    { times: 1 },
  );
  await expect(await chat.ask("How is my portfolio doing?")).toContainText(
    "₹2,35,000",
  );
  expect(chat.requests).toHaveLength(1);

  // This time another question's result is delivered. It must never be shown.
  await page.route(
    "**/api/companion/ask",
    async (route) => {
      const { request_id, book_id } = route.request().postDataJSON();
      const base = { version: 1, request_id, book_id };
      await route.fulfill({
        contentType: "application/x-ndjson",
        body: [
          { ...base, seq: 1, type: "accepted" },
          {
            ...base,
            seq: 2,
            type: "completed",
            result: { question: "Foreign result" },
          },
        ]
          .map((frame) => JSON.stringify(frame))
          .join("\n"),
      });
    },
    { times: 1 },
  );
  await chat.input.fill("What is my largest investment?");
  await chat.input.press("Enter");
  await expect(chat.panel.getByRole("alert")).toBeVisible();
  await expect(chat.log).not.toContainText("Foreign result");
  await expect(chat.input).toHaveValue("What is my largest investment?");
  await chat.panel.getByRole("button", { name: "Retry question" }).click();
  await expect(chat.turns).toHaveCount(2);
  await expect(chat.turns.last()).toContainText("Sample broad equity fund");
  const identities = chat.requests.map(
    (request) => request.postDataJSON().request_id,
  );
  expect(identities).toHaveLength(3);
  expect(identities[2]).toBe(identities[1]);
});

test("composing a word and starting a new line never send", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  await chat.input.fill("What is a SIP");
  await chat.input.evaluate((box) =>
    box.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Enter",
        bubbles: true,
        cancelable: true,
        isComposing: true,
      }),
    ),
  );
  await chat.input.press("Shift+Enter");
  await expect(chat.input).toHaveValue("What is a SIP\n");
  expect(chat.requests).toHaveLength(0);
  await chat.input.press("Enter");
  await expect(chat.turns).toHaveCount(1);
  expect(chat.requests).toHaveLength(1);
});

test.describe("on a phone", () => {
  test.use({
    hasTouch: true,
    isMobile: true,
    viewport: { width: 390, height: 844 },
  });
  test("the assistant is a page with a working Back and a way to resume", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await page.getByRole("link", { name: "Ask Kosh" }).tap();
    await expect(chat.input).toBeVisible();
    expect(hash(page)).toBe("#ai");
    // Opening the panel must not raise the keyboard over the suggestions.
    await expect(chat.input).not.toBeFocused();
    await expect(chat.panel.getByText("What would you like")).toBeInViewport();

    for (const question of questions.slice(0, 3)) {
      await chat.ask(question);
      await expect.poll(chat.gap).toBeLessThanOrEqual(24);
      await steady(page);
    }
    // A keyboard halves the space. The box being typed in stays visible.
    await page.setViewportSize({ width: 390, height: 460 });
    await expect(chat.input).toBeInViewport({ ratio: 1 });
    await expect.poll(chat.gap).toBeLessThanOrEqual(24);
    await page.setViewportSize({ width: 390, height: 844 });

    await chat.ask("take me to explore");
    expect(hash(page)).toBe("#scenario");
    await expect(chat.panel).toBeHidden();
    const back = page.getByRole("button", { name: "Back to chat" });
    const bar = (await back.boundingBox())!;
    const column = (await page.locator("#main-content").boundingBox())!;
    expect(column.y + column.height).toBeLessThanOrEqual(bar.y);
    await back.tap();
    await expect(chat.turns).toHaveCount(4);
    await page.goBack();
    await expect(page.locator("#main-content")).toBeVisible();
    expect(hash(page)).toBe("#scenario");
  });
});

for (const colorScheme of ["dark", "light"] as const)
  test(`the panel has no accessibility violations in ${colorScheme}`, async ({
    page,
    book,
  }) => {
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    const check = async () => {
      const { violations } = await new AxeBuilder({ page })
        .include("#assistant")
        .withTags(["wcag2a", "wcag2aa", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(
        violations.map(({ id, nodes }) => [id, nodes.map((n) => n.html)]),
      ).toEqual([]);
    };
    await check();
    for (const question of [
      "What if my largest investment fell by 10%?",
      "What can I do here?",
      "Can I reach my goal with 5,000 more a month?",
    ])
      await chat.ask(question);
    await check();
    await chat.panel.getByRole("button", { name: "Open full view" }).click();
    await check();
  });
