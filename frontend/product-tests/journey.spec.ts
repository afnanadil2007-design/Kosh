import { chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

// One conversation that moves through the app. Every step is checked on the page it changed.
test.use({ fixedDay: true, viewport: { width: 1366, height: 768 } });

const recorded = `fetch("/api/companion").then((reply) => reply.json()).then(
  ({ portfolio, active_goal, journal }) => JSON.stringify([portfolio, active_goal, journal]))`;

const spoken = [
  {
    name: "the ten steps",
    asks: [
      "Explain my portfolio to me simply.",
      "Which asset am I most exposed to?",
      "What happens if that asset falls by 15%?",
      "Show me.",
      "Now compare it with a 25% decline.",
      "Open Explore with the scenario configured.",
      "Explain the chart I am looking at.",
      "What if I contribute ₹5,000 more every month?",
      "Compare that with changing my goal date.",
      "Return me to Overview and summarize what we learned.",
    ],
  },
  {
    name: "the same journey in other words",
    asks: [
      "give me the simple version of what i own",
      "whats my biggest holding",
      "what if it dropped 15%",
      "bring it up on screen",
      "put that next to a 25% drop",
      "show me",
      "whats this picture telling me",
      "what if i put in 5000 more a month",
      "compare it with waiting longer",
      "take me home and recap what we did",
    ],
  },
];

for (const { name, asks } of spoken) {
  test(`${name} keeps its thread and moves the real page`, async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#overview`);
    const before = await page.evaluate(recorded);
    const chat = chatOn(page);
    await chat.open();
    const main = page.locator("#main-content");
    const equity = main.getByRole("spinbutton", { name: /broad equity/ });
    const [own, most, falls, show, against, open, chart, more, date, back] =
      asks as [
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
        string,
      ];

    await expect(await chat.ask(own)).toContainText("₹2,35,000");
    await expect(await chat.ask(most)).toContainText(
      "Sample broad equity fund",
    );
    await expect(await chat.ask(falls)).toContainText("₹2,08,000");

    await chat.ask(show);
    expect(hash(page)).toBe("#scenario");
    await expect(equity).toHaveValue("-15");
    await expect(main).toContainText("₹2,08,000");

    // Both falls stay in the answer, and each can be opened by itself.
    const both = await chat.ask(against);
    await expect(both).toContainText("₹2,08,000");
    await expect(both).toContainText("₹1,90,000");
    await both.getByRole("button", { name: /^Open .15%/ }).click();
    await expect(equity).toHaveValue("-15");
    await both.getByRole("button", { name: /^Open .25%/ }).click();
    await expect(equity).toHaveValue("-25");

    await chat.ask(open);
    await expect(equity).toHaveValue("-25");
    await expect(main).toContainText("₹1,90,000");
    const told = await chat.ask(chart);
    await expect(told).toContainText("two bars");
    await expect(told).toContainText("₹1,90,000");

    await expect(await chat.ask(more)).toContainText("₹20,000 a month");
    const ways = await chat.ask(date);
    await expect(ways).toContainText("First way");
    await expect(ways).toContainText("Second way");
    await expect(ways).toContainText("no growth");
    await ways.getByRole("button", { name: "Open the second" }).click();
    await expect(main.locator('input[type="date"]')).toHaveValue("2039-11-27");

    const recap = await chat.ask(back);
    expect(hash(page)).toBe("#overview");
    for (const figure of ["₹2,08,000", "₹1,90,000", "₹20,000 a month"])
      await expect(recap).toContainText(figure);
    await steady(page);
    // Ten answers and two buttons later, nothing they own or planned has changed.
    expect(await page.evaluate(recorded)).toBe(before);
  });
}

test("a guess is shown as a guess and can be corrected", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const guess = await chat.ask(
    "If only the shaky half of my holdings had a bad month, say a tenth gone, what then?",
  );
  await expect(guess).toContainText("If by “the shaky half” you mean");
  await expect(guess).toContainText("76.6% of your total, though, not half");
  await guess.getByRole("button", { name: "Sample gold fund" }).click();
  await expect(chat.turns).toHaveCount(2);
  await expect(chat.turns.last()).toContainText("₹2,32,000");
});
