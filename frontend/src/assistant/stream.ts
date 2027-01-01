import type { components } from "../schema";
import { isKnownIntent, type Card, type Intent } from "../app/routes";
import { companionFetch, readJSON, request } from "../shared/api";
import type { Answer } from "../shared/types";

/**
 * Reads one streamed answer and refuses anything out of order, out of place or unmatched.
 * A page change is only released once the saved answer lists the same request.
 */
export type AskPayload = components["schemas"]["AssistantRequest"];
type AskEvent = components["schemas"]["AskEvent"];
export type Progress = { label?: string; card?: Card };
export type Outcome = { answer: Answer; intents: Intent[] };

const LIMITS = { events: 64, line: 1_048_576, total: 2_097_152 };
const stages: Record<NonNullable<AskEvent["stage"]>, string> = {
  context: "Looking at your question…",
  reading: "Reading your book…",
  model: "Thinking it through…",
  validation: "Checking the answer…",
};
const labels = new Set([
  "Waiting for the Free-tier request window…",
  "Looking for relevant sources…",
  "Reading recorded data…",
  "Checking portfolio coverage…",
  "Reading your holdings…",
  "Checking your goal…",
  "Checking your scenario…",
  "Comparing monthly contributions…",
  "Reading the strategy results…",
  "Simulating the sample rules…",
  "Looking up local sources…",
]);

/** The answer may or may not exist on the server. It is worth asking for it once more. */
export class DeliveryError extends Error {}
const interrupted = () =>
  new DeliveryError("Kosh couldn’t receive the complete answer.");
function must(condition: unknown): asserts condition {
  if (!condition) throw interrupted();
}

function checked(body: AskPayload, answer: Answer | null | undefined): Answer {
  must(answer);
  must(
    answer.id === body.request_id &&
      answer.book_id === body.book_id &&
      answer.conversation_id === (body.conversation_id || body.request_id) &&
      answer.question === body.question &&
      answer.as_of === body.as_of &&
      (answer.parent_answer_id ?? null) === (body.parent_answer_id ?? null) &&
      (body.expected_revision == null ||
        answer.book_revision === body.expected_revision),
  );
  // An answer may not claim a hosted model that this question never allowed.
  must(answer.mode !== "model" || (body.use_model && body.consent));
  must(
    answer.context &&
      Array.isArray(answer.blocks) &&
      answer.blocks.length <= 256 &&
      answer.blocks.every(
        (block) =>
          typeof block?.text === "string" && Array.isArray(block.numeric_refs),
      ) &&
      Array.isArray(answer.warnings) &&
      Array.isArray(answer.tools) &&
      Array.isArray(answer.citations),
  );
  return answer;
}

function belongs(body: AskPayload, event: AskEvent) {
  return (
    event?.version === 1 &&
    event.request_id === body.request_id &&
    event.book_id === body.book_id &&
    event.thread_id === (body.conversation_id || body.request_id) &&
    Number.isSafeInteger(event.revision) &&
    event.revision >= 0 &&
    (body.expected_revision == null ||
      event.revision === body.expected_revision)
  );
}

/** Mirrors the server's hash of the whole request, including the defaults it fills in. */
async function requestDigest(body: AskPayload) {
  must(globalThis.crypto?.subtle);
  const sent = JSON.parse(JSON.stringify(body)) as AskPayload;
  const draft = sent.scenario_draft;
  const payload = {
    navigation_screen: null,
    scenario_pending: null,
    expected_revision: null,
    conversation_id: null,
    parent_answer_id: null,
    tool_names: null,
    ...sent,
    workspace: sent.workspace
      ? {
          previous_route: null,
          instrument: null,
          scenario: null,
          practice: null,
          ...sent.workspace,
        }
      : null,
    context: sent.context
      ? ({
          screen: null,
          strategy_view: null,
          source_version: null,
          action_id: null,
          instrument: null,
          goal_id: null,
          scenario_id: null,
          scenario_snapshot: null,
          experiment_id: null,
          paper_order_id: null,
          strategy_family: null,
          period_start: null,
          period_end: null,
          article_id: null,
          profile_version: null,
          goal_version: null,
          chart: null,
          selected_date: null,
          ...sent.context,
        } satisfies Required<NonNullable<AskPayload["context"]>>)
      : null,
    scenario_draft: draft
      ? {
          weights: {},
          base_revision: null,
          ...draft,
          plan: { assignments: {}, root_id: null, ...draft.plan },
        }
      : null,
  } satisfies Required<AskPayload>;
  // Match compact, sorted Python JSON even for numeric keys and non-ASCII text.
  const keys = new Set<string>();
  JSON.stringify(payload, (key, value) => {
    keys.add(key);
    return value;
  });
  const json = JSON.stringify(payload, [...keys].sort()).replace(
    /[\u007f-\uffff]/g,
    (character) =>
      "\\u" + character.charCodeAt(0).toString(16).padStart(4, "0"),
  );
  const bytes = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(json),
  );
  return Array.from(new Uint8Array(bytes), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

/** Fetches an answer that was saved although its delivery failed. It never replays actions. */
export async function recover(body: AskPayload, signal?: AbortSignal) {
  const limit = AbortSignal.timeout(5000);
  const event = await request<AskEvent>(
    `/ask/${encodeURIComponent(body.request_id)}/result?book_id=${encodeURIComponent(body.book_id)}`,
    undefined,
    signal ? AbortSignal.any([signal, limit]) : limit,
  );
  must(
    belongs(body, event) &&
      event.seq === 1 &&
      (event.type === "completed" || event.type === "cancelled") &&
      (event.type === "cancelled") === (event.result?.mode === "cancelled") &&
      event.result?.request_digest === (await requestDigest(body)),
  );
  return checked(body, event.result);
}

/** Applies the protocol's ordering rules one event at a time. */
class Reader {
  private lines = new Map<number, string>();
  private pending?: AskEvent;
  private tools = 0;
  private finished: AskEvent[] = [];
  private intents: Intent[] = [];
  private validated = false;
  private parts?: number;
  private closed = false;
  answer?: Answer;
  failure?: string;

  constructor(
    private body: AskPayload,
    private report: (progress: Progress) => void,
  ) {}

  accept(line: string) {
    must(line.length <= LIMITS.line);
    if (!line.trim()) return;
    const event = JSON.parse(line) as AskEvent;
    must(belongs(this.body, event));
    if (this.lines.get(event.seq) === line) return; // A repeated delivery.
    const terminal = event.type === "completed" || event.type === "cancelled";
    must(
      !this.closed &&
        this.lines.size < LIMITS.events &&
        event.seq === this.lines.size + 1 &&
        (event.type === "accepted") === (this.lines.size === 0) &&
        (!event.result || terminal) &&
        (!this.validated ||
          event.type ===
            (this.parts === undefined ? "message_ready" : "completed")),
    );
    this.lines.set(event.seq, line);
    this.closed = terminal || event.type === "failed";
    this.apply(event);
  }

  private apply(event: AskEvent) {
    switch (event.type) {
      case "accepted":
        return;
      case "activity":
        must(event.stage && Object.hasOwn(stages, event.stage));
        return this.report({
          label:
            event.label && labels.has(event.label)
              ? event.label
              : stages[event.stage],
        });
      case "tool_started":
        this.tools += 1;
        must(
          !this.pending &&
            event.tool &&
            event.tool_id === `${this.body.request_id}.${this.tools}`,
        );
        this.pending = event;
        return;
      case "tool_completed":
      case "tool_failed":
        must(
          this.pending &&
            event.tool_id === this.pending.tool_id &&
            event.tool === this.pending.tool,
        );
        this.pending = undefined;
        if (event.type === "tool_completed") {
          must(/^[a-f0-9]{64}$/.test(event.result_digest ?? ""));
          this.finished.push(event);
        }
        return;
      case "card":
        must(event.card);
        return this.report({ card: event.card });
      case "intent":
        must(event.intent && isKnownIntent(event.intent));
        this.intents.push(event.intent);
        return;
      case "validated":
        must(!this.pending);
        this.validated = true;
        return;
      case "message_ready":
        must(
          this.validated &&
            event.part_ids &&
            event.part_ids.length <= 256 &&
            event.part_ids.every(
              (id, index) => id === `${this.body.request_id}.${index}`,
            ),
        );
        this.parts = event.part_ids.length;
        return;
      case "completed":
        return this.complete(checked(this.body, event.result));
      case "cancelled":
        if (event.result) {
          this.answer = checked(this.body, event.result);
          must(this.answer.mode === "cancelled");
        }
        return;
      case "failed":
        this.failure = event.error || "Kosh could not complete this request.";
        return;
      default:
        throw interrupted();
    }
  }

  private complete(answer: Answer) {
    must(answer.mode !== "cancelled" && this.parts === answer.blocks.length);
    // Every read that was announced must also be in the stored record.
    must(
      this.finished.every(
        (event) =>
          answer.receipts?.some(
            (receipt) =>
              receipt.tool === event.tool &&
              receipt.result_digest === event.result_digest &&
              receipt.thread_id === event.thread_id &&
              receipt.turn_id === this.body.request_id &&
              receipt.book_id === this.body.book_id &&
              receipt.revision === event.revision,
          ) ||
          answer.agent?.calls?.some(
            (call) =>
              call.name === event.tool &&
              call.result_digest === event.result_digest,
          ),
      ),
    );
    const stored = answer.agent?.intents ?? [];
    must(
      stored.length === this.intents.length &&
        stored.every(
          (intent, index) =>
            intent.id === this.intents[index]?.id &&
            intent.kind === this.intents[index]?.kind,
        ),
    );
    this.answer = answer;
  }

  outcome(): Outcome {
    if (this.failure) throw new Error(this.failure);
    must(this.answer);
    return { answer: this.answer, intents: this.intents };
  }
}

async function read(
  body: AskPayload,
  signal: AbortSignal,
  report: (progress: Progress) => void,
): Promise<Outcome> {
  const response = await companionFetch(
    "/ask",
    body,
    signal,
    "application/x-ndjson, application/json",
  ).catch((error: unknown) => {
    if (signal.aborted) throw error;
    throw new DeliveryError(
      "Kosh lost the connection before receiving an answer.",
    );
  });
  must(response.status < 500);
  const type = response.headers.get("content-type") ?? "";
  if (!response.ok) await readJSON(response); // Throws the server's own message.
  must(type.includes("application/x-ndjson") && response.body);

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8", { fatal: true });
  const events = new Reader(body, report);
  let waiting = "";
  let received = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      received += value?.byteLength ?? 0;
      must(received <= LIMITS.total);
      waiting += decoder.decode(value, { stream: !done });
      const lines = waiting.split("\n");
      waiting = lines.pop() ?? "";
      lines.forEach((line) => events.accept(line));
      must(waiting.length <= LIMITS.line);
      if (done) break;
    }
    events.accept(waiting);
  } catch (cause) {
    void reader.cancel().catch(() => undefined);
    if (signal.aborted) throw cause;
    throw interrupted();
  } finally {
    reader.releaseLock();
  }
  return events.outcome();
}

export async function ask(
  body: AskPayload,
  signal: AbortSignal,
  report: (progress: Progress) => void,
  seconds: number,
): Promise<Outcome> {
  const limit = AbortSignal.timeout(seconds * 1000);
  try {
    return await read(body, AbortSignal.any([signal, limit]), report);
  } catch (error) {
    if (limit.aborted && !signal.aborted)
      throw new DeliveryError("Kosh didn’t respond in time.");
    throw error;
  }
}
