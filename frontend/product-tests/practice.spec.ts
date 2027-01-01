import type { Page } from "@playwright/test";
import { accessible, chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

type Order = { id: string; units: string; filled: string; open: boolean };
type Account = {
  id: string;
  name: string;
  value: string;
  cash: string;
  fees: string;
  orders: Order[];
};

const inr = (value: string) => {
  const amount = Number(value);
  const digits = Number.isInteger(amount) ? 0 : 2;
  return `₹${amount.toLocaleString("en-IN", { minimumFractionDigits: digits, maximumFractionDigits: digits })}`;
};

/** Paper Practice as a person finds it, with the server's own records to check it against. */
function practiceOn(page: Page, origin: string) {
  const main = page.locator("#main-content");
  const ticket = main.locator('[data-focus="paper.order"]');
  const api = `${origin}/api/companion`;
  return {
    main,
    ticket,
    units: ticket.getByLabel("Units"),
    place: ticket.getByRole("button", { name: /with pretend money$/ }),
    orders: main.locator("[data-order]"),
    accounts: async () =>
      (
        (await (await page.request.get(`${api}/paper`)).json()) as {
          accounts: Account[];
        }
      ).accounts,
    /** Runs a strategy test and starts an account from it, the way the page asks for it. */
    async start() {
      await page.goto(`${origin}/#lab`);
      await main.getByRole("button", { name: "Run the comparison" }).click();
      await main
        .getByRole("button", { name: "Practise it with pretend money" })
        .click();
      await main.getByRole("button", { name: "Start practising" }).click();
      await expect(ticket).toBeVisible();
    },
  };
}

test.describe("on a laptop", () => {
  test.use({ viewport: { width: 1366, height: 768 } });

  test("an account is opened from a test, and an order costs what it said", async ({
    page,
    book,
  }) => {
    const practice = practiceOn(page, book.origin);
    const { main, ticket, units, place, orders } = practice;
    await page.goto(`${book.origin}/#paper`);
    await expect(main).toContainText("strategy test");
    await accessible(page);
    await practice.start();

    await units.fill("0");
    await expect(place).toBeDisabled();
    await units.fill("12");
    await expect(ticket.locator(".facts")).toContainText("12 units at");
    const pays = ticket.locator(".sum dd");
    await expect(pays).toHaveText(/₹/);
    const cost = await pays.innerText();
    const before = (await practice.accounts())[0]!;
    expect(before.orders).toEqual([]); // costing it recorded nothing
    await expect(place).toBeEnabled();
    await place.click();

    const row = orders.first();
    await expect(row).toHaveAttribute("data-status", "filled");
    await expect(row).toContainText("Bought 12 units");
    await expect(row).toContainText(cost);
    await expect(row.getByRole("heading")).toBeFocused();
    const after = (await practice.accounts())[0]!;
    await expect(main.locator('[data-focus="paper.account"] .hero')).toHaveText(
      inr(after.value),
    );
    expect(Number(before.value) - Number(after.value)).toBeCloseTo(
      Number(after.fees),
      2,
    );
    await accessible(page);
    await steady(page);
  });

  test("an order that can’t be paid for says why and can’t be placed", async ({
    page,
    book,
  }) => {
    const practice = practiceOn(page, book.origin);
    await practice.start();
    await practice.units.fill("999999");
    await expect(practice.ticket).toContainText(/is free|at most/);
    await expect(practice.place).toBeDisabled();
    await practice.ticket.getByRole("button", { name: /^As many/ }).click();
    await expect(practice.place).toBeEnabled();
  });

  test("a half filled order can be finished or cancelled, and a lost reply is asked about once", async ({
    page,
    book,
  }) => {
    const practice = practiceOn(page, book.origin);
    const { ticket, units, place, orders } = practice;
    await practice.start();
    const outcome = ticket.getByLabel("What the pretend broker does");

    await units.fill("10");
    await outcome.selectOption({ label: "Fill half, then the rest" });
    await place.click();
    await expect(orders.first()).toContainText("5 of 10 filled");
    await orders
      .first()
      .getByRole("button", { name: "Cancel the rest" })
      .click();
    await expect(orders.first()).toContainText("Cancelled after 5 of 10");

    await units.fill("4");
    await outcome.selectOption({ label: "Lose the reply" });
    await place.click();
    await expect(orders).toHaveCount(2);
    await expect(orders.first()).toContainText("No reply yet");
    await orders.first().getByRole("button", { name: "Check again" }).click();
    await expect(orders.first()).toContainText("Bought 4 units");
    expect((await practice.accounts())[0]!.orders).toHaveLength(2);
  });

  test("the chat costs an order and fills it in, and only the person places it", async ({
    page,
    book,
  }) => {
    const practice = practiceOn(page, book.origin);
    const { ticket, units, place, orders } = practice;
    await practice.start();
    const chat = chatOn(page);
    await chat.open();
    await chat.ask("what would 10 units cost?");
    const costed = await chat.ask("gold");
    await expect(costed).toContainText(
      "10 units of Sample gold fund would cost",
    );
    await chat.ask("what about 20?");
    const filled = await chat.ask("fill it in");
    await expect(filled.locator('[data-act="done"]')).toContainText(
      "Filled in the practice order",
    );
    await expect(units).toHaveValue("20");
    await expect(
      ticket.getByLabel("Investment").locator("option:checked"),
    ).toHaveText(/gold/i);
    expect((await practice.accounts())[0]!.orders).toEqual([]);

    await place.click();
    await expect(orders.first()).toContainText("Bought 20 units");
    const told = await chat.ask("what hapened to my last order?");
    await expect(told).toContainText("You bought 20 units");

    // Asked afresh from another page, it sounds like a real order. That one is refused.
    await chat.panel.getByRole("button", { name: "New chat" }).click();
    await page.getByRole("link", { name: "Explore" }).click();
    const refused = await chat.ask("sell 5 units of gold");
    await expect(refused).toContainText("never places real orders");
    await refused
      .getByRole("button", { name: "Practise it with pretend money" })
      .click();
    await expect(units).toHaveValue("5");
    expect(hash(page)).toBe("#paper");
    await expect(
      ticket.getByRole("button", { name: "Sell", exact: true }),
    ).toHaveAttribute("aria-pressed", "true");
    expect((await practice.accounts())[0]!.orders).toHaveLength(1);
    await steady(page);
  });
});

test.describe("on a phone", () => {
  test.use({
    viewport: { width: 360, height: 800 },
    hasTouch: true,
    isMobile: true,
  });

  test("the whole order fits and is easy to reach", async ({ page, book }) => {
    const practice = practiceOn(page, book.origin);
    await practice.start();
    await practice.units.fill("10");
    await practice.place.click();
    await expect(practice.orders.first()).toContainText("Bought 10 units");
    await steady(page);
    await accessible(page);
  });
});
