import { chatOn } from "./chat";
import { expect, test } from "./fictional";

test("conversations can be found, renamed, resumed and deleted", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#ai`);
  const chat = chatOn(page);
  const list = page.getByRole("navigation", { name: "Conversations" });
  const fresh = chat.panel.getByRole("button", { name: "New chat" });
  await chat.ask("What is my largest investment?");
  await fresh.click();
  await expect(chat.turns).toHaveCount(0);
  await expect(chat.input).toHaveValue("");
  await chat.ask("What is a SIP?");
  const largest = list.getByRole("button", {
    name: "What is my largest investment?",
    exact: true,
  });

  await list.getByLabel("Search conversations").fill("sip");
  await expect(largest).toHaveCount(0);
  await list.getByLabel("Search conversations").fill("");

  // An unfinished question stays with its own conversation.
  await chat.input.fill("half a thought");
  await largest.click();
  await expect(chat.input).toHaveValue("");
  await expect(chat.log).toContainText("Sample broad equity fund");
  await list
    .getByRole("button", { name: "What is a SIP?", exact: true })
    .click();
  await expect(chat.input).toHaveValue("half a thought");
  await page.reload();
  await expect(chat.input).toHaveValue("half a thought");
  await expect(chat.log).toContainText("What is a SIP?");

  await list.getByLabel("Options for What is a SIP?").click();
  await list.getByRole("button", { name: "Rename" }).click();
  await page.getByLabel("Conversation name").fill("Regular investing");
  await page.getByRole("button", { name: "Save name" }).click();
  await expect(chat.panel.locator(".chat-head :is(h1, h2)")).toHaveText(
    "Regular investing",
  );

  await list.getByLabel("Options for Regular investing").click();
  await list.getByRole("button", { name: "Delete" }).click();
  await page.getByRole("button", { name: "Delete conversation" }).click();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(chat.turns).toHaveCount(0);
  await expect(list.locator("li")).toHaveCount(1);
  const kept = await page.request
    .get(`${book.origin}/api/companion/answers`)
    .then((reply) => reply.json());
  expect(kept.map((turn: { question: string }) => turn.question)).toEqual([
    "What is my largest investment?",
  ]);

  // Closing hands the keyboard back to the button that opened it.
  await chat.panel.getByRole("button", { name: "Close Ask Kosh" }).click();
  await expect(page.locator("#ask-kosh")).toBeFocused();
  await page.keyboard.press("Enter");
  await expect(chat.input).toBeVisible();
});

test("asking for earlier chats opens the list when it is folded away", async ({
  page,
  book,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`${book.origin}/#ai`);
  const chat = chatOn(page);
  await chat.ask("What is a SIP?");
  const list = page.getByRole("navigation", { name: "Conversations" });
  await expect(list).toBeHidden();
  const turn = await chat.ask("Where are my earlier chats?");
  await expect(list).toBeVisible();
  await expect(turn.locator('[data-act="done"]')).toHaveCount(1);
  await list
    .getByRole("button", { name: "What is a SIP?", exact: true })
    .click();
  await expect(list).toBeHidden();
});
