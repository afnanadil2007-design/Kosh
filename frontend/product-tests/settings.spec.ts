import type { Page } from "@playwright/test";
import { accessible, chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

type Book = {
  setup: {
    revision: number;
    profile: { depth: string; interests: string; note: string };
  };
  profiles: unknown[];
  portfolio: unknown;
  goals: unknown;
};
const book$ = async (page: Page, origin: string) =>
  (await (await page.request.get(`${origin}/api/companion`)).json()) as Book;

test.describe("on a laptop", () => {
  test.use({ viewport: { width: 1366, height: 768 } });

  test("an answer changes only after it is reviewed and saved", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#profile`);
    const main = page.locator("#main-content");
    const before = await book$(page, book.origin);
    await main.getByLabel("Show me the workings").check();
    await main.getByLabel("Fees and costs").check();
    const bar = main.getByRole("group", { name: "Unsaved changes" });
    await expect(bar).toContainText("Show me the workings");
    await expect(bar).toContainText("Fees and costs");
    await bar.getByRole("button", { name: "Undo" }).click();
    await expect(bar).toHaveCount(0);
    expect((await book$(page, book.origin)).setup).toEqual(before.setup);

    await main.getByLabel("Show me the workings").check();
    await accessible(page);
    await bar.getByRole("button", { name: "Save changes" }).click();
    await expect(bar).toHaveCount(0);
    await expect(main.getByLabel("Show me the workings")).toBeChecked();
    const after = await book$(page, book.origin);
    expect(after.setup.profile.depth).toBe("detailed");
    expect(after.profiles).toHaveLength(before.profiles.length + 1);
    expect([after.portfolio, after.goals]).toEqual([
      before.portfolio,
      before.goals,
    ]);
    await main.getByText("How your answers changed").click();
    await expect(main.locator(".memory-history")).toContainText(
      "Explanations: I’m new to investing → Show me the workings",
    );
  });

  test("two windows don’t undo each other’s changes", async ({
    page,
    book,
    context,
  }) => {
    await page.goto(`${book.origin}/#profile`);
    const other = await context.newPage();
    await other.goto(`${book.origin}/#profile`);
    await page.getByLabel("Fees and costs").check();
    await other.getByLabel("I know the basics").check();
    await other.getByRole("button", { name: "Save changes" }).click();
    await expect(
      other.getByRole("group", { name: "Unsaved changes" }),
    ).toHaveCount(0);

    const save = page.getByRole("button", { name: "Save changes" });
    await save.click();
    await expect(page.getByRole("alert")).toContainText(
      "changed in another window",
    );
    await save.click();
    await expect(
      page.getByRole("group", { name: "Unsaved changes" }),
    ).toHaveCount(0);
    const { profile } = (await book$(page, book.origin)).setup;
    expect(profile).toMatchObject({ depth: "familiar", interests: "costs" });
  });

  test("the AI connection is described as it is, and Local only holds in every window", async ({
    page,
    book,
    context,
  }) => {
    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    const turn = await chat.ask("show me the ai status");
    await expect(turn.locator('[data-act="done"]')).toContainText(
      "AI connection",
    );
    expect(hash(page)).toBe("#profile");
    const connection = page.locator('[data-focus="profile.ai"]');
    await expect(connection).toContainText(
      "This copy of Kosh was started offline, so nothing is sent.",
    );
    await connection.getByRole("button", { name: "Local only" }).click();
    await expect(connection).toContainText(
      "keep every question on this computer",
    );
    await expect(chat.panel).toContainText("Local only");

    const other = await context.newPage();
    await other.goto(`${book.origin}/#profile`);
    const theirs = other.locator('[data-focus="profile.ai"]');
    await expect(
      theirs.getByRole("button", { name: "Local only" }),
    ).toHaveAttribute("aria-pressed", "true");
    await theirs.getByRole("button", { name: "Auto" }).click();
    await expect(
      connection.getByRole("button", { name: "Auto" }),
    ).toHaveAttribute("aria-pressed", "true");
  });

  test("answers and chats are deleted only after saying exactly what goes", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#profile`);
    const chat = chatOn(page);
    await chat.open();
    await chat.ask("what is my largest investment?");
    const before = await book$(page, book.origin);
    await page.getByRole("button", { name: "Choose what to delete" }).click();
    const dialog = page.getByRole("dialog");
    await expect(
      dialog.getByRole("button", { name: "Continue" }),
    ).toBeDisabled();
    await dialog.getByLabel("Your note").check();
    await expect(dialog.getByLabel(/^All your chats/)).toBeChecked();
    await dialog.getByRole("button", { name: "Continue" }).click();
    await expect(dialog).toContainText("1 answer in total");
    await accessible(page);
    expect((await book$(page, book.origin)).setup).toEqual(before.setup);

    await dialog.getByRole("button", { name: "Delete for good" }).click();
    await expect(dialog).toHaveCount(0);
    await expect(chat.turns).toHaveCount(0);
    const after = await book$(page, book.origin);
    expect(after.setup.profile.note).toBe("");
    expect([after.portfolio, after.goals]).toEqual([
      before.portfolio,
      before.goals,
    ]);
    const answers = await page.request.get(
      `${book.origin}/api/companion/answers`,
    );
    expect(await answers.json()).toEqual([]);
    await chat.ask("what is my largest investment?"); // the chat still works
  });

  test("the theme follows the choice, survives a reload and can match the device", async ({
    page,
    book,
  }) => {
    await page.emulateMedia({ colorScheme: "dark" });
    await page.goto(`${book.origin}/#profile`);
    const root = page.locator("html");
    await expect(root).toHaveAttribute("data-theme", "dark");
    await page.getByRole("button", { name: "Light", exact: true }).click();
    await expect(root).toHaveAttribute("data-theme", "light");
    await page.reload();
    await expect(root).toHaveAttribute("data-theme", "light");
    await accessible(page);
    await page.getByRole("button", { name: "Match device" }).click();
    await expect(root).toHaveAttribute("data-theme", "dark");
    await page.emulateMedia({ colorScheme: "light" });
    await expect(root).toHaveAttribute("data-theme", "light");
  });
});

test.describe("on a phone", () => {
  test.use({
    viewport: { width: 360, height: 800 },
    hasTouch: true,
    isMobile: true,
  });

  test("changes can be saved from anywhere on the page", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#profile`);
    await page.getByLabel("I know the basics").check();
    await expect(
      page.getByRole("button", { name: "Save changes" }),
    ).toBeInViewport();
    await steady(page);
    await accessible(page);
  });
});
