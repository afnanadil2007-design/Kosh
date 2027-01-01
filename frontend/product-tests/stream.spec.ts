import { expect, test } from "@playwright/test";
import { ask, DeliveryError, type AskPayload } from "../src/assistant/stream";

// The reader runs here without a page. It must refuse any stream that isn't exactly one answer
// to the question that was sent, because that answer can move the interface.
const body = {
  book_id: "book",
  request_id: "this_request",
  question: "Show my ₹5,000 goal 🎯",
  as_of: "2026-12-16",
  expected_revision: 7,
  conversation_id: "thread",
  parent_answer_id: "prior",
  workspace: { route: "overview" },
  use_model: false,
  consent: false,
} as AskPayload;
const digest = "a".repeat(64);
const intent = { kind: "navigate", id: "this_request.1", route: "lab" };
const answer = {
  id: "this_request",
  book_id: "book",
  book_revision: 7,
  as_of: body.as_of,
  conversation_id: "thread",
  question: body.question,
  parent_answer_id: "prior",
  context: {},
  mode: "deterministic",
  blocks: [{ text: "₹1", numeric_refs: [] }],
  warnings: [],
  citations: [],
  tools: [],
  receipts: [],
  agent: {
    calls: [{ name: "navigate", detail: "", result_digest: digest }],
    intents: [intent],
  },
};
const tool = { tool: "navigate", tool_id: "this_request.1" };
type Event = Record<string, unknown>;
const numbered = (events: Event[]) =>
  events.map((event, index) => ({
    version: 1,
    request_id: "this_request",
    book_id: "book",
    revision: 7,
    thread_id: "thread",
    at: "2026-12-16T12:00:00+00:00",
    seq: index + 1,
    ...event,
  }));
const parts: Event[] = [
  { type: "accepted" },
  { type: "activity", stage: "reading" },
  { type: "tool_started", ...tool },
  { type: "tool_completed", ...tool, result_digest: digest },
  { type: "intent", intent },
  { type: "validated" },
  { type: "message_ready", part_ids: ["this_request.0"] },
  { type: "completed", result: answer },
];
const good = numbered(parts);

const actual = globalThis.fetch;
test.beforeAll(() => {
  // The product code uses the browser's timers through window.
  (globalThis as { window?: unknown }).window ??= globalThis;
});
test.afterEach(() => {
  globalThis.fetch = actual;
});

function deliver(events: Event[], end = "\n") {
  const bytes = new TextEncoder().encode(
    events.map((event) => JSON.stringify(event)).join("\n") + end,
  );
  globalThis.fetch = async () =>
    new Response(
      new ReadableStream({
        start(controller) {
          // Odd sizes split characters such as ₹ and 🎯 between two chunks.
          for (let at = 0; at < bytes.length; at += 83)
            controller.enqueue(bytes.slice(at, at + 83));
          controller.close();
        },
      }),
      { headers: { "content-type": "application/x-ndjson" } },
    );
  return ask(body, new AbortController().signal, () => undefined, 5);
}

test("a complete stream gives one answer and its page change", async () => {
  const { answer: got, intents } = await deliver(good);
  expect(got.question).toBe(body.question);
  expect(intents).toEqual([intent]);
});

test("a line delivered twice counts once", async () => {
  const { intents } = await deliver([...good.slice(0, 5), ...good.slice(4)]);
  expect(intents).toHaveLength(1);
});

const without = (type: string) =>
  numbered(parts.filter((event) => event.type !== type));
const changed = (type: string, change: Event) =>
  good.map((event) =>
    "type" in event && event.type === type ? { ...event, ...change } : event,
  );
const wrong: Record<string, Event[]> = {
  "an event is missing": good.filter((event) => event.seq !== 4),
  "an event repeats with other content": [
    ...good.slice(0, 5),
    { ...good[4], intent: { ...intent, route: "journal" } },
    ...good.slice(5),
  ],
  "it belongs to another book": changed("validated", { book_id: "other" }),
  "it belongs to another chat": changed("validated", { thread_id: "other" }),
  "the records changed meanwhile": changed("validated", { revision: 8 }),
  "it ends before the answer": good.slice(0, -1),
  "it skips validation": without("validated"),
  "a page change is not in the saved answer": changed("completed", {
    result: { ...answer, agent: { ...answer.agent, intents: [] } },
  }),
  "the saved answer has a page change nobody announced": without("intent"),
  "a tool result differs from the saved one": changed("tool_completed", {
    result_digest: "b".repeat(64),
  }),
  "the answer is to another question": changed("completed", {
    result: { ...answer, question: "Something else" },
  }),
  "it claims a hosted answer nobody allowed": changed("completed", {
    result: { ...answer, mode: "model" },
  }),
  "something follows the answer": numbered([...parts, { type: "activity" }]),
};
for (const [reason, events] of Object.entries(wrong))
  test(`nothing is shown or opened when ${reason}`, async () => {
    await expect(deliver(events)).rejects.toBeInstanceOf(DeliveryError);
  });

test("a failure is told in the server's words and is not a lost answer", async () => {
  const failed = numbered([
    { type: "accepted" },
    { type: "failed", error: "Choose a target date in the future." },
  ]);
  const problem = await deliver(failed).catch((error: Error) => error);
  expect(problem).toMatchObject({
    message: "Choose a target date in the future.",
  });
  expect(problem).not.toBeInstanceOf(DeliveryError);
});
