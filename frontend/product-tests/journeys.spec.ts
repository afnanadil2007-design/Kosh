import { chatOn, hash, steady } from "./chat";
import { expect, test } from "./fictional";

// The prompts are the owner's own words, including the spelling that used to fail.
test.use({ viewport: { width: 1366, height: 768 } });

test("A: asking to go somewhere really goes there, and Back works", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const main = page.locator("#main-content");

  await expect(
    await chat.ask("can you take me to the stratergy studio"),
  ).toContainText("Opened Strategy Studio");
  expect(hash(page)).toBe("#lab");
  await expect(main).toHaveAttribute("data-route", "lab");

  const help = await chat.ask("what can i do here?");
  await expect(help).toContainText("Compare a rule with holding");
  await expect(help).toContainText("Showed Test settings in Strategy Studio");
  await expect(main.locator('[data-focus="lab.compare"]')).toBeInViewport();

  await chat.ask("take me back to my portfolio");
  expect(hash(page)).toBe("#overview");
  await page.goBack();
  await expect(main).toHaveAttribute("data-route", "lab");

  // The conversation never closed, moved or covered the page.
  await expect(chat.turns).toHaveCount(3);
  const column = (await main.boundingBox())!;
  const dock = (await chat.panel.boundingBox())!;
  expect(column.x + column.width).toBeLessThanOrEqual(dock.x + 1);
  await steady(page);
});

test.describe("a beginner's own book", () => {
  test.use({ sample: "beginner" });

  test("B: an example needs no holding, and follow-ups act on it", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#scenario`);
    const chat = chatOn(page);
    await chat.open();

    await expect(await chat.ask("what can i do here?")).toContainText(
      "Move a price",
    );
    const example = await chat.ask(
      "i dont understand, explain it properly giving an example scenario",
    );
    await expect(example).toContainText("₹60 in Fund A and ₹40 in Fund B");
    await expect(example).toContainText("Made-up numbers");
    await expect(example).not.toContainText("Select a");

    const simpler = await chat.ask("Make that simpler");
    await expect(simpler).toContainText("Fund A loses ₹12");
    const both = await chat.ask("show both cases");
    await expect(both).toContainText("Fund A falls by 20%");
    await expect(both).toContainText("Fund A rises by 20%");
    const changed = await chat.ask("try 10% instead");
    await expect(changed).toContainText("Fund A falls by 10%");
    await expect(changed).toContainText("₹94");
    await expect(changed).toContainText("₹106");
    expect(hash(page)).toBe("#scenario");
  });

  test("C: a price what-if is exact, shared with Explore and never saved", async ({
    page,
    book,
  }) => {
    const state = async () =>
      (await page.request.get(`${book.origin}/api/companion`)).json();
    const before = await state();
    expect(before.portfolio.equity.value).toBe("15360.00");

    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    const ten = await chat.ask(
      "What if the larger investment fell by 10%, keeping everything else the same?",
    );
    for (const figure of ["₹650", "₹5,850", "₹14,710", "4.23%"])
      await expect(ten).toContainText(figure);
    await expect(ten).toContainText("42.32% of your total with cash");

    // The baseline is the recorded value, not the previous answer.
    const twenty = await chat.ask("What if 20%?");
    for (const figure of ["₹1,300", "₹5,200", "₹14,060", "8.46%"])
      await expect(twenty).toContainText(figure);

    const smallest = await chat.ask("Which holding is smallest?");
    await expect(smallest).toContainText(
      "Infosys is your smallest investment by recorded value, at ₹6,280",
    );
    await expect(smallest).toContainText("Cash is lower at ₹2,580");

    await chat.ask("what if my larger investment fell by 10%?");
    await chat.ask("Show the result in Explore");
    expect(hash(page)).toBe("#scenario");
    const main = page.locator("#main-content");
    await expect(main.locator(".hero")).toHaveText("₹14,710");
    await expect(main).toContainText("Nothing is saved");
    const change = main.getByRole("spinbutton", {
      name: "Unidentified holding, change in percent",
    });
    await expect(change).toHaveValue("-10");

    // The same what-if can be changed by hand.
    await change.fill("-25");
    await expect(main.locator(".hero")).toHaveText("₹13,735");
    await chat.ask("Undo that preview");
    await expect(main.locator(".hero")).toHaveText("₹15,360");
    await expect(change).toHaveValue("0");

    const after = await state();
    expect(after.setup.revision).toBe(before.setup.revision);
    expect(after.portfolio).toEqual(before.portfolio);
    expect(after.scenarios).toEqual(before.scenarios);
    await steady(page);
  });

  test("F: another thread, another page and a reload keep the right subject", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#overview`);
    const chat = chatOn(page);
    await chat.open();
    await chat.ask("What if the larger investment fell by 10%?");
    await chat.panel.getByRole("button", { name: "New chat" }).click();
    await expect(chat.turns).toHaveCount(0);

    // A new chat has nothing to refer back to, so it asks instead of guessing.
    const lost = await chat.ask("What if 20%?");
    await expect(lost).not.toContainText("₹14,060");
    await expect(
      await chat.ask("Which investment has the least recorded value?"),
    ).toContainText("Infosys is your smallest investment");

    await page.getByRole("link", { name: "Explore" }).click();
    await chat.panel
      .getByRole("button", { name: "Show conversations" })
      .click();
    await chat.panel
      .getByRole("button", {
        name: "What if the larger investment fell by 10%?",
        exact: true,
      })
      .click();
    await expect(chat.turns).toHaveCount(1);
    await expect(await chat.ask("What if 20%?")).toContainText("₹14,060");

    await page.reload();
    await chat.open();
    await expect(chat.turns).toHaveCount(2);
    await expect(await chat.ask("and 5%?")).toContainText("₹15,035");
  });
});

test("D: a goal is compared, refined and only changed by the person", async ({
  page,
  book,
}) => {
  const goal = async () => {
    const state = await page.request.get(`${book.origin}/api/companion`);
    return (await state.json()).active_goal;
  };
  const before = await goal();
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();

  const five = await chat.ask("what if i add 5000 more a month?");
  await expect(five).toContainText("₹20,000 a month");
  await expect(await chat.ask("use 500 more")).toContainText("₹20,500 a month");
  await expect(
    await chat.ask("do it again for a different date"),
  ).toContainText("27 October 2035");

  // Explore draws the same figure that the conversation gave.
  const shown = await chat.ask("Show the result in Explore");
  await expect(shown).toContainText("Showed the what-if in Explore");
  const main = page.locator("#main-content");
  await expect(main.getByLabel(/each month/i).first()).toHaveValue(/20500/);
  const spoken = (await chat.turns.nth(2).textContent())!;
  const hero = (await main.locator(".hero").first().textContent())!;
  expect(spoken).toContain(hero.trim());

  const target = await chat.ask("change my target to 30 lakh");
  await expect(target).toContainText("₹30,00,000");
  expect(await goal()).toEqual(before);
  await target.getByRole("button", { name: "Review this goal" }).click();
  const form = page.getByRole("dialog", { name: "Change your goal" });
  await expect(form.getByLabel("How much do you need?")).toHaveValue("3000000");
  await expect(form).toContainText("What changes");
  await form.getByRole("button", { name: "Close" }).click();
  expect(await goal()).toEqual(before);
});

test("a different mix is shared with Explore and can be undone", async ({
  page,
  book,
}) => {
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  const mix = await chat.ask("what if i had 60% in the equity fund?");
  await expect(mix).toContainText("₹1,80,000 to ₹1,41,000");
  await mix.getByRole("button", { name: "Open in Explore" }).click();
  const main = page.locator("#main-content");
  const equity = main.getByRole("spinbutton", { name: /equity fund, share/ });
  await expect(equity).toHaveValue("60");
  await expect(main).toContainText("₹51,272.73");

  // The page and the conversation keep changing one what-if.
  await equity.fill("50");
  await expect(main).toContainText("₹1,17,500");
  await expect(await chat.ask("and gold at 30%")).toContainText("₹70,500");
  await expect(
    main.getByRole("spinbutton", { name: /gold fund, share/ }),
  ).toHaveValue("30");
  await chat.ask("undo that preview");
  await expect(equity).toHaveValue("76.6");
  await steady(page);
});

test.describe("typed records", () => {
  test.use({ sample: "beginner" });
  test("a balance said in words only fills in the form", async ({
    page,
    book,
  }) => {
    await page.goto(`${book.origin}/#sources`);
    const main = page.locator("#main-content");
    await main.getByLabel("ISIN").fill("INE002A01018");
    const chat = chatOn(page);
    await chat.open();
    await main.getByRole("button", { name: "Import a CSV" }).click();
    await expect(await chat.ask("add 12 units of infosys")).toContainText(
      "Filled in the records form",
    );
    // What was typed before stays, and the new balance goes beside it.
    await expect(main.getByLabel("ISIN").first()).toHaveValue("INE002A01018");
    await expect(main.getByLabel("ISIN").nth(1)).toHaveValue("INE009A01021");
    await expect(main.getByLabel("Units").nth(1)).toHaveValue("12");
    await chat.ask("add an entry for 5000 cash");
    await expect(main.getByLabel("Cash balance (optional)")).toHaveValue(
      "5000",
    );
    const state = await page.request.get(`${book.origin}/api/companion`);
    expect((await state.json()).sources).toHaveLength(1);
  });
});

test("E: the Journal page opens, its contents stay unread", async ({
  page,
  book,
}) => {
  const secret = "zephyr-quartz-81";
  const entry = await page.request.post(
    `${book.origin}/api/companion/journal`,
    {
      headers: { "X-Kosh-Local": "1", Origin: book.origin },
      data: {
        title: "Private note",
        text: `I felt uneasy about ${secret}.`,
        tags: [],
      },
    },
  );
  expect(entry.ok(), await entry.text()).toBe(true);
  await page.goto(`${book.origin}/#overview`);
  const chat = chatOn(page);
  await chat.open();
  // Read each reply from the server itself. A browser may drop its copy once the page is done with it.
  const streams: string[] = [];
  await page.route("**/api/companion/ask", async (route) => {
    const response = await route.fetch();
    streams.push(await response.text());
    await route.fulfill({ response });
  });

  await expect(await chat.ask("Can you read my Journal?")).toContainText(
    /can’t|cannot|don’t|never/,
  );
  await chat.ask("open my Journal");
  expect(hash(page)).toBe("#journal");
  await expect(page.locator("#main-content")).toContainText(secret);
  await expect(await chat.ask("summarize it")).not.toContainText(secret);
  expect(streams).toHaveLength(3);
  for (const reply of streams) expect(reply).toContain("completed");
  expect(streams.join("\n")).not.toContain(secret);
});

test("on a laptop screen the goal can be saved without looking for the button", async ({
  page,
  book,
}) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  await page.goto(`${book.origin}/#overview`);
  await page.getByRole("button", { name: "Edit goal" }).click();
  const dialog = page.getByRole("dialog");
  await expect(dialog.locator(".in-words")).toHaveText("25 lakh");
  await dialog.getByLabel("Added each month").fill("20000");
  const save = dialog.getByRole("button", { name: "Use this plan" });
  await expect(save).toBeInViewport({ ratio: 1 });
  await save.click();
  // A refusal is brought into view, above the buttons that stay in place.
  const reason = dialog.getByText("Tick the box about older prices first.");
  await expect(reason).toBeInViewport({ ratio: 1 });
  const [below, above] = [await save.boundingBox(), await reason.boundingBox()];
  expect(above!.y + above!.height).toBeLessThanOrEqual(below!.y);
});
