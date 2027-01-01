import { readFile } from "node:fs/promises";
import type { Page } from "@playwright/test";
import type { State } from "../src/shared/types";
import { accessible, chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

const phone = { width: 390, height: 844 };

/** The Journal as a person finds it, with the server's own record to check it against. */
function journalOn(page: Page, origin: string) {
  const main = page.locator("#main-content");
  const past = main.getByRole("region", { name: "Past entries" });
  return {
    main,
    past,
    text: main.getByLabel("What did you notice or decide?"),
    title: main.getByLabel("Title, optional"),
    entry: main.getByRole("article", { name: "Open entry" }),
    row: (title: string) =>
      past.getByRole("button", { name: new RegExp(`^${title}`) }),
    press: (name: string) =>
      main.getByRole("button", { name, exact: true }).click(),
    async read() {
      const reply = await page.request.get(`${origin}/api/companion`);
      return ((await reply.json()) as State).journal;
    },
    async open(place = "") {
      await page.goto(`${origin}/#journal${place}`);
      await expect(past).toBeAttached();
    },
  };
}

test("a draft survives a reload and a lost answer, and is saved once", async ({
  page,
  book,
}) => {
  const journal = journalOn(page, book.origin);
  await journal.open();
  await journal.press("Save entry");
  await expect(
    journal.main.getByText("Write a few words first."),
  ).toBeVisible();
  await expect(journal.text).toBeFocused();
  await journal.press("What would change my mind?");
  await expect(journal.title).toHaveValue("What would change my mind?");
  await expect(journal.text).toBeFocused();
  await journal.text.fill("A price more than a month old.");
  await journal.main.locator("summary", { hasText: "Add tags" }).click();
  await journal.main
    .getByLabel("Tags", { exact: true })
    .fill("dates, prices, dates");
  await expect(journal.main.getByText("Draft kept in this tab.")).toBeVisible();
  await page.reload();
  await expect(journal.text).toHaveValue("A price more than a month old.");

  await journal.press("Clear");
  await expect(journal.text).toHaveValue("");
  await journal.press("Undo");
  await expect(journal.text).toHaveValue("A price more than a month old.");

  // The server saves it, but its answer never arrives.
  await page.route(
    "**/api/companion/journal",
    async (route) => {
      await route.fetch();
      await route.abort("failed");
    },
    { times: 1 },
  );
  await journal.press("Save entry");
  const heading = journal.entry.getByRole("heading", { level: 2 });
  await expect(heading).toHaveText("What would change my mind?");
  await expect(heading).toBeFocused();
  const [saved, ...others] = await journal.read();
  expect(others).toEqual([]);
  expect(saved).toMatchObject({
    text: "A price more than a month old.",
    tags: ["dates", "prices"],
  });
  expect(hash(page)).toBe(`#journal/${saved!.id}`);
  await page.reload();
  await expect(heading).toHaveText("What would change my mind?");
  await page.goBack();
  await expect(journal.text).toHaveValue("");
  expect(hash(page)).toBe("#journal");
});

test.describe("with entries", () => {
  test.use({ sample: "journal" });

  test("two windows never overwrite or outlive each other's changes", async ({
    page,
    book,
    context,
  }) => {
    const here = journalOn(page, book.origin);
    const window = await context.newPage();
    const there = journalOn(window, book.origin);
    await here.open();
    await here.row("Comparing costs").click();
    await here.press("Edit");
    await here.text.fill("My version of the same entry.");
    await here.press("Stop editing");
    await expect(here.entry).toContainText("Two examples used different fees.");
    await expect(here.entry).toContainText("changes here that aren’t saved");

    await there.open(hash(page).replace("#journal", ""));
    await there.press("Edit");
    await there.text.fill("The other window saved first.");
    await there.press("Save changes");
    await expect(there.entry).toContainText("The other window saved first.");
    // This window hears about it without being touched.
    await expect(here.entry).toContainText("The other window saved first.");

    await here.press("Continue");
    const clash = here.main.getByRole("alert");
    await expect(clash).toContainText("The other window saved first.");
    await expect(
      here.main.getByRole("button", { name: "Save changes" }),
    ).toBeDisabled();
    await accessible(page);
    await here.press("Keep my version");
    await here.press("Save changes");
    await expect(here.entry).toContainText("My version of the same entry.");
    await expect(there.entry).toContainText("My version of the same entry.");

    await here.press("Edit");
    await here.text.fill("Words that were never saved.");
    await there.press("Delete");
    await there.press("Delete it");
    await expect(there.row("Comparing costs")).toHaveCount(0);
    await expect(
      here.main.getByText("That entry is no longer in this book."),
    ).toBeVisible();
    // The unsaved copy goes with it.
    expect(
      await page.evaluate(() => JSON.stringify(Object.values(sessionStorage))),
    ).not.toContain("Words that were never saved.");
    expect(await here.read()).toHaveLength(5);
  });

  test("search, tags and dates narrow the list", async ({ page, book }) => {
    const { open, past, press, row } = journalOn(page, book.origin);
    await open();
    const rows = past.locator(".entry-row");
    const goal = past.getByText(/^Approved the goal/);
    await expect(rows).toHaveCount(6);
    await expect(goal).toBeVisible();
    await expect(past.getByRole("heading", { level: 3 }).nth(1)).toHaveText(
      "18 Nov 2026",
    );

    await past.getByLabel("Search your entries").fill("FEES");
    await expect(rows).toHaveCount(1);
    await expect(past.getByRole("status")).toContainText("1 entry");
    await expect(goal).toHaveCount(0);
    await press("Show everything");
    await past.getByText("Tag and dates").click();
    await past.getByLabel("Tag", { exact: true }).selectOption("questions");
    await expect(rows).toHaveCount(2);
    await past.getByLabel("From").fill("2026-11-17");
    await past.getByLabel("Until").fill("2026-11-17");
    await expect(past.getByRole("status")).toContainText("No entries");
    await past.getByLabel("Tag", { exact: true }).selectOption("");
    await expect(rows).toHaveCount(2);
    await expect(row("Comparing costs")).toBeVisible();
    await press("Show everything");
    await expect(rows).toHaveCount(6);
  });

  test("an entry can be read beside an earlier one, and downloaded", async ({
    page,
    book,
  }) => {
    const { open, row, entry, press } = journalOn(page, book.origin);
    await open();
    await row("A date to check").click();
    await entry
      .getByLabel("Read this beside an earlier entry")
      .selectOption({ label: "16 Nov 2026: What I noticed" });
    await expect(entry.getByRole("blockquote")).toContainText(
      "I can leave a goal undecided",
    );
    await expect(entry).toContainText("What would you keep or reconsider");
    await accessible(page);

    const arriving = page.waitForEvent("download");
    await press("Download");
    const file = await arriving;
    expect(file.suggestedFilename()).toBe("kosh-private-entry.json");
    expect(JSON.parse(await readFile(await file.path(), "utf8"))).toMatchObject(
      {
        title: "A date to check",
      },
    );

    await press("Open the earlier entry");
    await expect(entry.getByRole("heading", { level: 2 })).toHaveText(
      "What I noticed",
    );
    await page.goBack();
    await expect(entry.getByRole("heading", { level: 2 })).toHaveText(
      "A date to check",
    );
    // Nothing was written before this one, so there is nothing to put beside it.
    await row("The first comparison").click();
    await expect(entry).toContainText("the same dates and the same money");
    await expect(entry.getByRole("heading", { name: "Look back" })).toHaveCount(
      0,
    );
  });

  test("on a phone the list and an entry take turns", async ({
    page,
    book,
  }) => {
    await page.setViewportSize(phone);
    await page.emulateMedia({ reducedMotion: "reduce" });
    const { open, past, row, entry, text, press } = journalOn(
      page,
      book.origin,
    );
    for (const colorScheme of ["light", "dark"] as const) {
      await page.emulateMedia({ colorScheme, reducedMotion: "reduce" });
      await open();
      await expect(text).toBeHidden();
      await steady(page);
      await accessible(page);
      await row("The first comparison").click();
      await expect(entry.getByRole("heading", { level: 2 })).toBeFocused();
      await expect(entry.getByRole("heading", { level: 2 })).toBeInViewport();
      await expect(past).toBeHidden();
      await steady(page);
      await accessible(page);
      await page.goBack();
      await expect(entry).toHaveCount(0);
      await expect(row("The first comparison")).toBeFocused();
      await expect(row("The first comparison")).toBeInViewport();
      await press("New entry");
      await expect(text).toBeFocused();
      await expect(past).toBeHidden();
      await steady(page);
      await accessible(page);
      await press("All entries");
      await expect(past).toBeVisible();
      await expect(
        past.getByRole("button", { name: "New entry" }),
      ).toBeFocused();
    }
  });

  test("the assistant points at the form without closing what is open", async ({
    page,
    book,
  }) => {
    const { open, row, entry, press } = journalOn(page, book.origin);
    await open();
    await row("Separating cash").click();
    const place = hash(page);
    const chat = chatOn(page);
    await chat.open();
    await chat.ask("I want to write a new entry");
    await expect(
      page.getByRole("button", { name: "New entry" }),
    ).toHaveAttribute("data-spotlight", "");
    await expect(entry).toContainText("before trying a new split");
    await page.getByRole("button", { name: "Open full view" }).click();
    await expect(entry).toBeHidden();
    await page.getByRole("button", { name: "Dock beside the page" }).click();
    await expect(entry).toContainText("before trying a new split");
    expect(hash(page)).toBe(place);
    // Choosing Journal again goes back to its start.
    await page.getByRole("link", { name: "Journal", exact: true }).click();
    await expect(entry).toHaveCount(0);
    await press("What would change my mind?");
  });

  test("a strategy test can be written about, and opened again", async ({
    page,
    book,
  }) => {
    const { main, text, entry, press, read } = journalOn(page, book.origin);
    const chart = main.locator('[data-focus="lab.result"]');
    const run = async (before = "none") => {
      await main.getByRole("button", { name: "Run the comparison" }).click();
      await expect(chart).not.toHaveAttribute("data-run", before);
      return (await chart.getAttribute("data-run"))!;
    };
    await page.goto(`${book.origin}/#lab`);
    const first = await run();
    await press("Write it in your Journal");
    const linked = main.getByLabel("A strategy test this is about");
    await expect(linked).toHaveValue(first);
    await expect(text).toBeFocused();
    await text.fill("Fewer trades than I expected.");

    // Coming back about another test must not quietly change what this draft is about.
    await page.goto(`${book.origin}/#lab`);
    await press("Change the test");
    await main.getByText("Dates, split and costs").click();
    await main.getByLabel("Fee per trade").fill("0.3");
    const second = await run(first);
    await press("Write it in your Journal");
    await expect(text).toHaveValue("Fewer trades than I expected.");
    await expect(linked).toHaveValue(first);
    await press("Link the test you just opened instead");
    await expect(linked).toHaveValue(second);
    await press("Save entry");
    await expect(entry).toContainText("About your test of");
    expect((await read())[0]).toMatchObject({ experiment_id: second });
    await press("Open it");
    await expect(chart).toHaveAttribute("data-run", second);
  });
});

test.describe("in a book of your own", () => {
  test.use({ sample: "beginner" });

  test("a kept copy shows what has changed since", async ({ page, book }) => {
    const { main, open, text, entry, press } = journalOn(page, book.origin);
    await open();
    await text.fill("All of it is in three places.");
    await main.getByLabel(/^Your recorded total/).check();
    await press("Save entry");
    const total = entry.getByRole("row", { name: /^Recorded total/ });
    await expect(total.getByRole("cell")).toHaveText([
      /^₹15,360,/,
      /^₹15,360,/,
    ]);

    const post = async (path: string, data: object) => {
      const reply = await page.request.post(
        `${book.origin}/api/companion${path}`,
        { headers: { "X-Kosh-Local": "1" }, data },
      );
      expect(reply.ok(), await reply.text()).toBe(true);
      return reply.json();
    };
    const { cash } = (
      (await (
        await page.request.get(`${book.origin}/api/companion`)
      ).json()) as State
    ).portfolio;
    const batch = await post("/sources", {
      text: [
        "version,original_id,account_id,effective_at,kind,instrument,quantity,amount,fee,currency,basis,price",
        `kosh-observation-v1,c1,second,${cash.as_of},cash,,,1000,,INR,,`,
      ].join("\n"),
      provider: "manual",
      source_id: "second account",
      account_id: "second",
      captured_at: new Date().toISOString(),
    });
    await post(`/sources/${batch.id}/approve`, { acknowledge_partial: true });
    await page.reload();
    await expect(total.getByRole("cell")).toHaveText([
      /^₹15,360,/,
      /^₹16,360,/,
    ]);
    await accessible(page);
  });
});
