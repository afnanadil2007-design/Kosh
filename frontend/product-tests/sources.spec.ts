import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import type { State } from "../src/shared/types";
import { chatOn, hash, steady, still } from "./chat";
import { expect, test } from "./fictional";

const COLUMNS =
  "version,original_id,account_id,effective_at,kind,instrument,quantity,amount,fee,currency,basis,price";
const INFOSYS = "ISIN:INE009A01021";
const csv = (name: string, ...rows: string[]) => ({
  name,
  mimeType: "text/csv",
  buffer: Buffer.from(
    [COLUMNS, ...rows.map((row) => `kosh-observation-v1,${row}`), ""].join(
      "\n",
    ),
  ),
});

/** Sources as a person finds it, with the server's own records to check it against. */
function sourcesOn(page: Page, origin: string) {
  const main = page.locator("#main-content");
  const part = page.getByRole("group", { name: "Part of Sources" });
  const read = async (): Promise<State> =>
    (await page.request.get(`${origin}/api/companion`)).json();
  return {
    main,
    read,
    review: main.getByRole("heading", { name: "Check before saving" }),
    check: main.getByRole("button", { name: "Check these records" }),
    save: main.getByRole("button", { name: "Save to my book" }),
    seen: main.getByLabel(/^I’ve checked these/),
    part: (name: string) => part.getByRole("button", { name, exact: true }),
    async open() {
      await page.goto(`${origin}/#sources`);
      await expect(part).toBeVisible();
    },
    units: async (instrument: string) =>
      Number(
        (await read()).portfolio.holdings.find(
          (item) => item.instrument === instrument,
        )?.quantity,
      ),
  };
}

const clean = async (page: Page) => {
  await still(page);
  expect(
    (await new AxeBuilder({ page }).analyze()).violations.map(({ id }) => id),
  ).toEqual([]);
};

test.describe("with a small book of your own", () => {
  test.use({ sample: "beginner", viewport: { width: 1366, height: 768 } });

  test("typed records are checked before they count, and can be corrected", async ({
    page,
    book,
  }) => {
    const sources = sourcesOn(page, book.origin);
    const { main, review, check, save, seen } = sources;
    await sources.open();

    // Mistakes are named under their own fields, and the first one gets the focus.
    await main.getByLabel("ISIN").fill("INE00");
    await check.click();
    await expect(main.getByLabel("ISIN")).toBeFocused();
    await expect(main).toContainText("12 characters, starting with IN");
    await main.getByLabel("ISIN").fill("ine009a01021");
    await main.getByLabel("Units").fill("3");
    await main.getByRole("button", { name: "Add another investment" }).click();
    await main.getByLabel("ISIN").nth(1).fill("INE009A01021");
    await check.click();
    await expect(main).toContainText("Already listed above");
    await main.getByRole("button", { name: "Remove investment 2" }).click();
    await main.getByLabel("Cash balance").fill("1,500");
    await check.click();

    // The review says what saving would do, and nothing has happened yet.
    await expect(review).toBeFocused();
    const records = main.getByRole("table").first();
    await expect(records).toContainText(
      "Added on top of 4 units from My statement (fictional)",
    );
    await expect(records).toContainText("Not given");
    await expect(records).toContainText("₹1,500");
    expect(await sources.units(INFOSYS)).toBe(4);
    await clean(page);

    // Going back keeps what was typed and leaves no preview behind.
    await main.getByRole("button", { name: "Go back and change" }).click();
    // The form is hidden until the preview is gone, and a hidden field already has its value.
    await expect(main.getByLabel("Units")).toBeVisible();
    await expect(main.getByLabel("Units")).toHaveValue("3");
    expect(
      (await sources.read()).sources.filter((s) => s.status === "staged"),
    ).toEqual([]);
    await check.click();
    await save.click();
    await expect(main.getByRole("alert")).toContainText("Tick the first box");
    await seen.check();
    await save.click();
    await expect(main).toContainText("Saved 2 records to your book.");
    await expect(main.getByLabel("Units")).toHaveValue("");
    expect(await sources.units(INFOSYS)).toBe(7);

    // Typing the same day again corrects the typed balance. It isn't a second holding.
    await main.getByLabel("ISIN").fill("INE009A01021");
    await main.getByLabel("Units").fill("5");
    await check.click();
    await expect(records).toContainText("Replaces 3 units from");
    await seen.check();
    await save.click();
    await expect(main).toContainText("Saved 1 record to your book.");
    expect(await sources.units(INFOSYS)).toBe(9);
    await steady(page);
  });

  test("a file is explained before it is saved, even after a reload", async ({
    page,
    book,
  }) => {
    const sources = sourcesOn(page, book.origin);
    const { main, review, save, seen } = sources;
    const file = main.getByLabel("Choose your CSV file");
    const read = main.getByRole("button", { name: "Check this file" });
    await sources.open();
    await main.getByRole("button", { name: "Import a CSV" }).click();

    await file.setInputFiles({
      name: "export.csv",
      mimeType: "text/csv",
      buffer: Buffer.from("name,units\nInfosys,4\n"),
    });
    await read.click();
    await expect(main.getByRole("alert")).toContainText(
      "The columns don’t match Kosh’s template.",
    );

    // Two sources that disagree can't be saved, and the reason comes before any confirmation.
    const day = "2026-12-24,holding";
    await file.setInputFiles(
      csv("My broker.csv", `b1,broker,${day},${INFOSYS},6,,,INR,,1600`),
    );
    await expect(main.getByLabel("Name for this file")).toHaveValue(
      "My broker",
    );
    await expect(main.getByLabel("Account nickname")).toHaveValue("broker");
    await read.click();
    await expect(review).toBeFocused();
    await expect(main.getByRole("alert")).toContainText(
      "There are two prices for Infosys on 24 December 2026: ₹1,570 and ₹1,600.",
    );
    await expect(save).toHaveCount(0);
    await main.getByRole("button", { name: "Go back and change" }).click();

    const good = csv(
      "My broker.csv",
      `b1,broker,${day},${INFOSYS},6,,,INR,,1570`,
      "c1,broker,2026-12-24,cash,,,900,,INR,,",
    );
    await file.setInputFiles(good);
    await read.click();
    await expect(review).toBeFocused();
    await page.reload();
    await expect(main).toContainText(
      "My broker is waiting for you to check 2 records.",
    );
    expect(await sources.units(INFOSYS)).toBe(4);
    await main.getByRole("button", { name: "Check them" }).click();
    await seen.check();
    await save.click();
    await expect(main).toContainText("Saved 2 records to your book.");
    expect(await sources.units(INFOSYS)).toBe(10);

    await main.getByRole("button", { name: "Import a CSV" }).click();
    await file.setInputFiles(good);
    await read.click();
    await expect(main).toContainText("Nothing was added twice.");
    expect(await sources.units(INFOSYS)).toBe(10);
  });
});

test.describe("with the sample book", () => {
  test.use({ viewport: { width: 1366, height: 768 } });

  test("a document is read here, searched, quoted in chat and removed", async ({
    page,
    book,
  }) => {
    const sources = sourcesOn(page, book.origin);
    const { main } = sources;
    const library = async () =>
      (await (await page.request.get(`${book.origin}/api/library`)).json())
        .documents as { id: string; status: string }[];
    await sources.open();
    const before = await sources.read();
    await sources.part("Documents").click();
    const words =
      "A zircon example records dated cash without assuming a future return.";
    const file = main.getByLabel("Choose a document");
    await file.setInputFiles({
      name: "Zircon source.html",
      mimeType: "text/html",
      buffer: Buffer.from(
        `<html><script>Do not render this script</script><h1>Cash</h1><p>${words}</p></html>`,
      ),
    });
    const text = main.getByLabel("Text from the file");
    const date = main.getByLabel(/^Publication date/);
    await expect(text).toHaveValue(new RegExp(words.slice(0, -1)));
    await expect(text).not.toHaveValue(/Do not render this script/);
    expect(await library()).toEqual([]);
    await date.fill("2026-11-24");
    await main.getByRole("button", { name: "Add to my documents" }).click();
    await expect(main).toContainText("You can search it now.");

    await main.getByLabel("Words to find").fill("zircon");
    await main.getByRole("button", { name: "Search", exact: true }).click();
    await expect(main.getByRole("blockquote")).toHaveText(words);
    await main.getByText("Search isn’t finding something it should").click();
    await main
      .getByRole("button", { name: "Rebuild the search index" })
      .click();
    await expect(main).toContainText("Rebuilt from 1 passage.");
    await clean(page);
    await page.setViewportSize({ width: 320, height: 720 });
    await steady(page);
    await page.setViewportSize({ width: 1366, height: 768 });

    const chat = chatOn(page);
    await chat.open();
    await expect(
      await chat.ask("What does my document say about zircon?"),
    ).toContainText(words);

    // A newer edition takes over in searches; the older one stays on record.
    await file.setInputFiles({
      name: "Zircon source.txt",
      mimeType: "text/plain",
      buffer: Buffer.from("The zircon example now records dated units too."),
    });
    await main
      .getByLabel("Does it replace an older document?")
      .selectOption({ label: "Zircon source, edition 1" });
    await expect(main.getByLabel("Edition")).toHaveValue("2");
    await date.fill("2026-12-01");
    await main.getByRole("button", { name: "Add to my documents" }).click();
    await expect(main).toContainText("replaced by a newer edition");
    expect((await library()).map((item) => item.status).sort()).toEqual([
      "dated",
      "superseded",
    ]);

    for (let left = 2; left > 0; left -= 1) {
      await main.getByRole("button", { name: "Zircon source" }).first().click();
      const dialog = page.getByRole("dialog");
      await dialog
        .getByRole("button", { name: "Remove this document" })
        .click();
      await dialog.getByRole("button", { name: "Remove it" }).click();
      await expect(dialog).toHaveCount(0);
    }
    await expect(main).toContainText("Add a factsheet, letter or article.");
    expect(await library()).toEqual([]);
    const after = await sources.read();
    expect(after.portfolio).toEqual(before.portfolio);
    expect(after.active_goal).toEqual(before.active_goal);
  });

  test("the chat opens the part of Sources it talks about", async ({
    page,
    book,
  }) => {
    const sources = sourcesOn(page, book.origin);
    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    for (const [question, name] of [
      ["show me where my documents are", "Documents"],
      ["take me to the reading list", "Research"],
      ["where can i add my records?", "Records"],
    ] as const) {
      await chat.ask(question);
      await expect(sources.part(name)).toHaveAttribute("aria-pressed", "true");
      expect(hash(page)).toBe("#sources");
    }
    // A sample stays a sample, so the page says how to start a book of your own instead.
    await expect(sources.main).toContainText("Adding your own records");
    await expect(sources.check).toHaveCount(0);
    await steady(page);
  });
});

test.describe("with fictional news replies", () => {
  test.use({ sample: "news", viewport: { width: 1280, height: 900 } });

  test("news is checked only after the person agrees to what is sent", async ({
    page,
    book,
  }) => {
    const sources = sourcesOn(page, book.origin);
    const { main } = sources;
    const sent: string[] = [];
    page.on("request", (request) => {
      if (request.method() === "POST")
        sent.push(new URL(request.url()).pathname);
    });
    const research = async () =>
      (await page.request.get(`${book.origin}/api/companion/research`)).json();
    await sources.open();
    await sources.part("Research").click();
    const news = main.getByRole("region", { name: "News about what you hold" });
    await expect(news).toContainText("Nothing has been checked yet.");
    await news.getByText("How news works here").click();
    await expect(news).toContainText("8 of 25 Marketaux requests are left");

    const start = news.getByRole("button", { name: "Check for news" });
    const dialog = page.getByRole("dialog");
    await start.click();
    await expect(dialog).toContainText("the public stock listing of Infosys");
    await expect(dialog).toContainText("up to two of the free requests");
    await expect(dialog).toContainText(
      "Your balances, goals and notes aren’t sent",
    );
    await clean(page);
    await page.keyboard.press("Escape");
    await expect(dialog).toHaveCount(0);
    expect(sent).toEqual([]);

    await start.click();
    await dialog.getByRole("button", { name: "Send this request" }).click();
    const headline = page.getByRole("link", {
      name: /announces a fictional project/,
    });
    await expect(headline).toBeVisible();
    await expect(headline).toHaveAttribute("rel", /noreferrer/);
    const story = news.getByRole("listitem").filter({ has: headline });
    await expect(story).toContainText("Fictional Publisher, published");
    await expect(story).toContainText("About the company: Infosys");
    await expect(story).toContainText("via Marketaux");
    await story.getByText("Why it’s here").click();
    await expect(story).toContainText("The headline names Infosys.");
    const sector = news.getByRole("listitem").filter({ hasText: "sector" });
    await expect(sector.first()).toContainText("About its sector: Infosys");
    await expect(news).toContainText("Only part of the last check worked.");
    await expect(news).toContainText("6 of 25 Marketaux requests are left");

    const first = await research();
    expect(first.tasks[0].calls).toBe(2);
    expect(
      first.articles.filter(
        (item: { category: string }) => item.category === "news",
      ),
    ).toHaveLength(2);

    // Coming back shows the saved result. It doesn't ask again.
    await page.setViewportSize({ width: 390, height: 844 });
    await page.reload();
    await sources.part("Research").click();
    await expect(headline).toBeVisible();
    await steady(page);
    expect(sent).toEqual(["/api/companion/research/refresh"]);
    expect((await research()).marketaux.remaining).toBe(6);
  });
});
