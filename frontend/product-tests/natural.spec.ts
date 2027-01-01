import { accessible, chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

// Ordinary, imperfect wording over several turns. Each step checks the app and not only the reply.
test.use({ fixedDay: true, viewport: { width: 1366, height: 768 } });

const recorded = `fetch("/api/companion").then((reply) => reply.json()).then(
  ({ portfolio, active_goal, journal }) => JSON.stringify([portfolio, active_goal, journal]))`;

test("a rambling conversation keeps its subject and moves the real controls", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const before = await page.evaluate(recorded);
  const chat = chatOn(page);
  await chat.open();
  const main = page.locator("#main-content");
  const equity = main.getByRole("spinbutton", { name: /broad equity/ });
  const gold = main.getByRole("spinbutton", { name: /gold/ });

  await expect(await chat.ask("hey what do i own")).toContainText("₹1,80,000");
  await expect(
    await chat.ask("what if the big one dropped like 15%"),
  ).toContainText("₹1,53,000");
  await chat.ask("ok show me that on the page");
  expect(hash(page)).toBe("#scenario");
  await expect(equity).toHaveValue("-15");
  await expect(main).toContainText("₹2,08,000");

  // A change of subject carries nothing over, and coming back still works.
  const aside = await chat.ask("whats a mutual fund btw");
  await expect(aside).toContainText("pools money");
  await expect(aside).not.toContainText("₹1,53,000");
  await expect(
    await chat.ask("what would that 15% drop do to my goal"),
  ).toContainText("₹27,000");

  await chat.ask("what if gold crashed 30% instead");
  await chat.ask("put it on the page");
  await expect(gold).toHaveValue("-30");
  await expect(equity).toHaveValue("0");

  await chat.ask("take me to paper practise");
  expect(hash(page)).toBe("#paper");
  await steady(page);
  expect(await page.evaluate(recorded)).toBe(before);
});

test("a pause in payments is shown, without offering what Explore can’t hold", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const paused = await chat.ask("can i skip a payment");
  await expect(paused).toContainText("1 payment skipped");
  const longer = await chat.ask("what about three months");
  await expect(longer).toContainText("3 payments skipped");
  await expect(longer).toContainText("₹45,000 less");
  await expect(
    longer.getByRole("button", { name: "Open in Explore" }),
  ).toHaveCount(0);

  const dated = await chat.ask("can i move my goal to 2036");
  await dated.getByRole("button", { name: "Open in Explore" }).click();
  expect(hash(page)).toBe("#scenario");
  await expect(page.locator('#main-content input[type="date"]')).toHaveValue(
    "2036-12-31",
  );
});

test("Kosh AI starts from the book, and a starting point asks its own question", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#ai`);
  const chat = chatOn(page);
  const portfolio = chat.log.getByRole("region", { name: "Your portfolio" });
  await expect(portfolio).toContainText("₹2,35,000");
  await expect(
    chat.log.getByRole("region", { name: "Education fund · sample" }),
  ).toContainText("₹9,10,000 short");
  const list = page.getByRole("navigation", { name: "Conversations" });
  await expect(list).toBeHidden();
  for (const colorScheme of ["dark", "light"] as const) {
    await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
    await accessible(page);
  }

  const fall = chat.log.getByRole("region", { name: "What if a price fell?" });
  await fall.getByText("40%").click();
  await fall.getByRole("button", { name: "Work it out" }).click();
  await expect(chat.turns).toHaveCount(1);
  await expect(chat.turns.last()).toContainText("₹1,08,000");
  await expect(portfolio).toHaveCount(0);
  await expect(list).toBeVisible();

  // On a phone the whole start fits, with the heading and the composer both in view.
  await page.setViewportSize({ width: 390, height: 844 });
  await chat.panel.getByRole("button", { name: "New chat" }).click();
  await expect(chat.log.getByText("What would you like")).toBeInViewport();
  await expect(chat.input).toBeInViewport();
  await expect(portfolio).toBeInViewport();
  await steady(page);
  await accessible(page);
});
