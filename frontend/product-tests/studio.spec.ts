import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

type Report = {
  rule: string;
  lines: { line: string; final: string; trades: number }[];
};
type Listed = { id: string; report: Report | null };

const whole = (value: string) =>
  `₹${Math.round(Number(value)).toLocaleString("en-IN")}`;

/** The Studio as a person finds it, with the server's own figures to check it against. */
function studioOn(page: Page, origin: string) {
  const main = page.locator("#main-content");
  const chart = main.locator('[data-focus="lab.result"]');
  const read = async () => {
    const reply = await page.request.get(`${origin}/api/companion`);
    return (await reply.json()).runs as Listed[];
  };
  return {
    main,
    chart,
    hero: main.locator(".versus .hero"),
    result: main.locator("#test-result"),
    day: main.locator("#one-day"),
    /** The chart as one control: arrow keys move through its days. */
    plot: chart.locator("svg[role=group]"),
    tests: read,
    async run() {
      const before = (await read()).length;
      await main.getByRole("button", { name: "Run the comparison" }).click();
      await expect(chart).toBeVisible();
      await expect(
        main.getByRole("heading", { name: "What was tested" }),
      ).toBeVisible();
      const tests = await read();
      expect(tests).toHaveLength(before + 1);
      return tests[0]!;
    },
  };
}

test.describe("on a laptop", () => {
  test.use({ viewport: { width: 1366, height: 768 } });

  test("a rule is run, read line by line and day by day, then changed", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#lab`);
    const studio = studioOn(page, book.origin);
    const { main, hero, day } = studio;
    const first = await studio.run();
    const [rule, rebalance, holding] = first.report!.lines as [
      Report["lines"][0],
      Report["lines"][0],
      Report["lines"][0],
    ];
    // The result takes focus, so a keyboard or screen reader user is told where they are.
    await expect(studio.result).toBeFocused();
    await expect(studio.result).toHaveText("Ended ahead of simply holding");
    await expect(hero).toHaveText(whole(rule.final));
    await expect(main.locator(".versus")).toContainText(whole(holding.final));
    await expect(main).toContainText("These prices are made up");

    await main.getByRole("button", { name: "Monthly rebalancing" }).click();
    await expect(hero).toHaveText(whole(rebalance.final));
    await main.getByRole("button", { name: "Quick trend rule" }).click();
    await main.getByRole("button", { name: "Fall from peak" }).click();
    await expect(studio.chart).toContainText(
      "Fall from the highest point so far",
    );

    // Every simulated trade can be opened as a day.
    await main.getByText(`All ${rule.trades} simulated trades`).click();
    const trades = main.getByRole("region", { name: "Simulated trades" });
    await expect(trades.locator("tbody tr")).toHaveCount(rule.trades);
    const row = trades.getByRole("button").first();
    const date = await row.textContent();
    await row.click();
    await expect(day).toHaveText(date!);
    await main.getByRole("button", { name: "Next trade" }).click();
    await expect(day).not.toHaveText(date!);

    const scan = await new AxeBuilder({ page }).analyze();
    expect(scan.violations.map((item) => item.id)).toEqual([]);

    // Changing one thing starts from this test, and the first result stays available.
    await main.getByRole("button", { name: "Change the test" }).click();
    await main.getByText("Dates, split and costs").click();
    await main.getByLabel("Fee per trade").fill("2");
    await expect(main).toContainText(
      "Each trading cost must be between 0% and 1%.",
    );
    await expect(
      main.getByRole("button", { name: "Run the comparison" }),
    ).toBeDisabled();
    await main.getByLabel("Fee per trade").fill("0.2");
    const second = await studio.run();
    expect(Number(second.report!.lines[0]!.final)).toBeLessThan(
      Number(rule.final),
    );
    await expect(hero).toHaveText(whole(second.report!.lines[0]!.final));
    await main.getByLabel("Earlier tests").selectOption(first.id);
    await expect(hero).toHaveText(whole(rule.final));
    await steady(page);
  });

  test("a rule of your own is read back before it can be confirmed", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#lab`);
    const studio = studioOn(page, book.origin);
    const { main } = studio;
    await main.getByText("Write your own rule").click();
    const confirm = main.getByRole("button", { name: "Confirm this rule" });
    const check = main.getByRole("button", { name: "Check the wording" });
    await main.getByLabel("Buy when, first measure, days").fill("15");
    await check.click();
    await expect(main).toContainText(
      "Kosh reads this as: Buy when the 15-day average rises above the 50-day average.",
    );
    await expect(confirm).toBeEnabled();

    // An edit after the check makes that wording stale.
    await main.getByLabel("Buy when, first measure, days").fill("10");
    await expect(confirm).toHaveCount(0);

    await main.getByRole("button", { name: "Edit as data" }).click();
    const data = main.getByLabel("Rule as data (JSON)");
    const written = await data.inputValue();
    await data.fill('{"entry": "buy everything"}');
    await check.click();
    await expect(main.getByRole("alert")).toBeVisible();
    await data.fill(written);
    await check.click();
    await main.getByLabel("Name", { exact: true }).fill("Ten and fifty");
    await confirm.click();
    await expect(
      main.getByRole("radio", { name: "Ten and fifty" }),
    ).toBeChecked();

    const made = await studio.run();
    expect(made.report!.rule).toBe("Ten and fifty");
    await expect(main.locator(".versus")).toContainText("Ten and fifty");
  });

  test("the chat reads the test on screen, moves the chart and only drafts a new one", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#lab`);
    const studio = studioOn(page, book.origin);
    const { main } = studio;
    const first = await studio.run();
    const chat = chatOn(page);
    await chat.open();

    const walk = await chat.ask("walk me through this result");
    await expect(walk).toContainText(whole(first.report!.lines[0]!.final));
    await expect(walk.locator(".card")).toHaveCount(0); // The page beside it has the table.
    await expect(await chat.ask("did it beat just holding?")).toContainText(
      "Yes.",
    );

    await expect(await chat.ask("show me the lowest point")).toContainText(
      "Showed the test in Strategy Studio",
    );
    await expect(
      main.getByRole("button", { name: "Fall from peak" }),
    ).toHaveAttribute("aria-pressed", "true");
    const lowest = await studio.day.textContent();
    await expect(studio.chart).toBeInViewport({ ratio: 0.9 });

    // A person who picked something meanwhile stays in charge of the page.
    const release = await chat.hold();
    await chat.input.fill("show me the last trade");
    await chat.input.press("Enter");
    await page.getByRole("link", { name: "Explore", exact: true }).click();
    release();
    await expect(chat.turns.last()).toContainText("On 5 October 2026");
    await expect(
      chat.turns.last().getByRole("button", { name: /Show the test/ }),
    ).toBeVisible();
    expect(hash(page)).toBe("#scenario");
    await page.goBack();
    await expect(studio.day).toHaveText(lowest!);

    const draft = await chat.ask("try the slower rule");
    await expect(draft).toContainText("Filled in the test form");
    await expect(
      main.getByRole("radio", { name: "Slow trend rule" }),
    ).toBeChecked();
    await chat.ask("what if the fee was 0.2%");
    await expect(main.getByLabel("Fee per trade")).toHaveValue("0.2");
    await expect(main.getByLabel("Fee per trade")).toBeInViewport();
    expect(await studio.tests()).toHaveLength(1);

    await studio.run();
    const compared = await chat.ask("did that do better?");
    await expect(compared).toContainText("No. The slow trend rule ended");
    await expect(compared.locator(".card")).toContainText("Quick trend rule");
    await compared
      .getByRole("button", { name: "Open the quick trend rule" })
      .click();
    await expect(studio.hero).toHaveText(whole(first.report!.lines[0]!.final));

    // The full view hides the page, but the test on it is still the subject.
    await chat.panel.getByRole("button", { name: "Open full view" }).click();
    expect(hash(page)).toBe("#ai");
    const costs = await chat.ask("what did trading cost?");
    await expect(costs.locator(".card")).toContainText("29 trades");
    await costs
      .getByRole("button", { name: "Open in Strategy Studio" })
      .click();
    expect(hash(page)).toBe("#lab");
    await steady(page);
  });
});

test("the chart answers a click and the arrow keys with the chat open", async ({
  page,
  book,
}) => {
  await page.setViewportSize({ width: 1024, height: 768 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(`${book.origin}/#lab`);
  const studio = studioOn(page, book.origin);
  await studio.run();
  const chat = chatOn(page);
  await chat.open();
  const { plot, day } = studio;
  await plot.scrollIntoViewIfNeeded();
  const box = (await plot.boundingBox())!;
  const end = await day.textContent();
  const at = { x: box.x + box.width * 0.6, y: box.y + box.height * 0.4 };
  // Nothing may lie over the chart where the person clicks.
  expect(
    await plot.evaluate(
      (element, { x, y }) => element.contains(document.elementFromPoint(x, y)),
      at,
    ),
  ).toBe(true);
  await page.mouse.click(at.x, at.y);
  await expect(day).not.toHaveText(end!);
  await expect(plot).toBeFocused();
  const clicked = await day.textContent();
  await page.keyboard.press("ArrowLeft");
  await expect(day).not.toHaveText(clicked!);
  await page.keyboard.press("ArrowRight");
  await expect(day).toHaveText(clicked!);
  await page.keyboard.press("End");
  await expect(day).toHaveText(end!);
  await steady(page);
});

test.describe("a book without prices", () => {
  test.use({ sample: "beginner", viewport: { width: 390, height: 844 } });

  test("says what is missing and offers the way to add it", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#lab`);
    const { main } = studioOn(page, book.origin);
    await expect(main).toContainText("First it needs daily prices");
    await expect(
      main.getByRole("button", { name: "Run the comparison" }),
    ).toHaveCount(0);
    await main.getByRole("button", { name: "Add price history" }).click();
    await expect(main.getByText("Use a CSV of daily prices")).toBeInViewport();
    await steady(page);
  });
});
