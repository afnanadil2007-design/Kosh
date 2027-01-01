import { chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

// One person, one conversation, twelve everyday requests, each checked on the page itself.
test.use({ fixedDay: true, viewport: { width: 1366, height: 768 } });

test("twelve everyday requests work in one conversation", async ({
  page,
  book,
}) => {
  test.setTimeout(90_000);
  const state = async () =>
    (await page.request.get(`${book.origin}/api/companion`)).json();
  const before = await state();
  await page.goto(`${book.origin}/#overview`);
  const main = page.locator("#main-content");
  const chat = chatOn(page);
  await chat.open();

  await test.step("1. opens a page from a misspelt name", async () => {
    await expect(await chat.ask("take me to the stratagy studo")).toContainText(
      "Opened Strategy Studio",
    );
    expect(hash(page)).toBe("#lab");
    await expect(
      page.getByRole("heading", { level: 1, name: "Strategy Studio" }),
    ).toBeVisible();
  });

  await test.step("2. explains the page with a worked example", async () => {
    const example = await chat.ask(
      "what is this page for? give me a freindly example",
    );
    await expect(example).toContainText("This is a made-up example");
    await expect(example).toContainText("simply holding");
  });

  await test.step("3. goes back and keeps the conversation", async () => {
    await chat.ask("ok go back to my portfolio");
    expect(hash(page)).toBe("#overview");
    await expect(chat.turns).toHaveCount(3);
  });

  await test.step("4. works out a fall from the recorded values", async () => {
    const fall = await chat.ask("what if my equity fund dropped 10%");
    for (const figure of ["₹18,000", "₹2,17,000", "7.66%"])
      await expect(fall).toContainText(figure);
  });

  await test.step("5. changes the size and keeps the baseline", async () => {
    const more = await chat.ask("actually make it 20%");
    for (const figure of ["₹1,80,000", "₹36,000", "₹1,99,000", "15.32%"])
      await expect(more).toContainText(figure);
  });

  const change = main.getByRole("spinbutton", {
    name: "Sample broad equity fund, change in percent",
  });
  await test.step("6. opens that comparison in Explore", async () => {
    await expect(await chat.ask("show that in explore")).toContainText(
      "Showed the what-if in Explore",
    );
    expect(hash(page)).toBe("#scenario");
    await expect(change).toHaveValue("-20");
    await expect(main.locator(".hero")).toHaveText("₹1,99,000");
  });

  await test.step("7. points at the real control", async () => {
    await expect(
      await chat.ask("where do I change the percentage?"),
    ).toContainText("Showed Price changes in Explore");
    await expect(
      main.locator('[data-focus="explore.prices"]'),
    ).toBeInViewport();
    await expect(change).toHaveValue("-20");
  });

  await test.step("8. explains the sum and what it assumes", async () => {
    const why = await chat.ask("explain that comparison and what it assumes");
    await expect(why).toContainText("₹1,80,000 × (100% − 20%) = ₹1,44,000");
    await expect(why).toContainText("Nothing else moves");
  });

  await test.step("9. drops the old subject for a new one", async () => {
    const dates = await chat.ask("How old are these prices?");
    await expect(dates).toContainText("27 October 2026");
    await expect(dates).not.toContainText("20%");
  });

  await test.step("10. opens the Journal and can’t read it", async () => {
    await expect(await chat.ask("open my journal")).toContainText(
      "I can’t read your entries",
    );
    expect(hash(page)).toBe("#journal");
  });

  await test.step("11. compares two ways to reach the goal", async () => {
    const paths = await chat.ask(
      "which is better, saving 20000 a month or finishing two years later?",
    );
    for (const text of ["₹4,40,000", "27 October 2036", "Saved plan"])
      await expect(paths).toContainText(text);
    await expect(paths).toContainText("choice is yours");
  });

  await test.step("12. explains a general idea without refusing", async () => {
    const idea = await chat.ask("whats inflation");
    await expect(idea).toContainText("prices rising over time");
  });

  // Twelve questions, twelve answers, and nothing recorded has changed.
  await expect(chat.turns).toHaveCount(12);
  const after = await state();
  expect(after.setup.revision).toBe(before.setup.revision);
  expect(after.portfolio).toEqual(before.portfolio);
  expect(after.active_goal).toEqual(before.active_goal);
  await steady(page);
});
