import { accessible, chatOn } from "./chat";
import { expect, test } from "./fictional";

const long = `${"I have been wondering about this for a while and want to be sure. ".repeat(14)}How is my portfolio doing?`;

/** Parts of the conversation that stick out of it sideways, or are cut off without a way to scroll. */
const sticksOut = (box: Element) => {
  const edge = box.getBoundingClientRect();
  return [...box.querySelectorAll("*")]
    .filter((item) => {
      const place = item.getBoundingClientRect();
      if (!place.width || item.closest(".sr-only, svg")) return false;
      let parent = item.parentElement;
      while (parent && parent !== box) {
        if (/auto|scroll/.test(getComputedStyle(parent).overflowX))
          return false;
        parent = parent.parentElement;
      }
      return place.right > edge.right + 1 || place.left < edge.left - 1;
    })
    .map((item) => `${item.tagName}.${item.className}`);
};

for (const size of [
  { width: 720, height: 450 }, // 1440×900 at 200% zoom
  { width: 1366, height: 768 },
  { width: 360, height: 800 },
])
  test(`a long conversation can be read and answered at ${size.width}×${size.height}`, async ({
    page,
    book,
  }) => {
    await page.setViewportSize(size);
    await page.goto(`${book.origin}/#ai`);
    const chat = chatOn(page);
    await expect(chat.input).toBeVisible();

    // The box grows with what is typed, up to a limit, and never leaves the screen.
    const small = (await chat.input.boundingBox())!.height;
    await chat.input.fill(long);
    await expect(chat.input).toBeInViewport({ ratio: 1 });
    const tall = (await chat.input.boundingBox())!.height;
    expect(tall).toBeGreaterThan(small);
    expect(tall).toBeLessThanOrEqual(Math.min(168, size.height * 0.3) + 1);
    await expect(
      chat.panel.getByRole("button", { name: "Send question" }),
    ).toBeInViewport({ ratio: 1 });

    for (const question of [
      long,
      "What if everything fell by 10%?",
      "Now compare it with a 25% decline",
      "which is better, saving 20000 a month or finishing two years later?",
      "Can you show me my holdings",
      "x".repeat(300),
      "what can i do here?",
      "What is missing from my records?",
    ]) {
      await chat.ask(question);
      await expect.poll(chat.gap).toBeLessThanOrEqual(24);
      await expect(chat.input).toBeInViewport({ ratio: 1 });
    }
    expect((await chat.input.boundingBox())!.height).toBe(small);
    expect(await chat.log.evaluate(sticksOut)).toEqual([]);
    await accessible(page);

    // Everything above can still be reached from the keyboard, and the way back is offered.
    await chat.log.focus();
    await page.keyboard.press("Home");
    await expect(chat.turns.first()).toBeInViewport();
    const jump = chat.panel.getByRole("button", { name: "Jump to latest" });
    await expect(jump).toBeInViewport({ ratio: 1 });
    await jump.click();
    await expect.poll(chat.gap).toBeLessThanOrEqual(24);
  });
