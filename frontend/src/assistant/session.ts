import { connections } from "../app/connections";
import { saved, Store } from "../app/store";
import type { Card, Intent } from "../app/routes";
import type { Workspace } from "../app/workspace";
import { request, requestId } from "../shared/api";
import type { Answer, PageContext, State as Book } from "../shared/types";
import { onScreen } from "../studio/screen";
import {
  hosted,
  MODE_KEY,
  readMode,
  saveMode,
  type Mode,
  type ModelStatus,
} from "./hosted";
import { ask, DeliveryError, recover, type AskPayload } from "./stream";

/**
 * Owns the conversation. Components read it and never hold a run themselves, so docking,
 * expanding, navigating or closing the panel cannot lose or repeat a question.
 */
export type Live = {
  id: string;
  thread: string;
  question: string;
  label: string;
  cards: Card[];
  hosted: boolean;
  phase: "working" | "stopping" | "uncertain";
};
export type Act = "running" | "done" | "failed" | "skipped";
type Retry = { question: string; share: boolean; payload?: AskPayload };

export type SessionState = {
  /** The history request: not started, running, loaded or failed. */
  history: "idle" | "loading" | "ready" | "failed";
  turns: Answer[];
  titles: Record<string, string>;
  older: "none" | "available" | "loading";
  thread: string;
  draft: string;
  live: Live | null;
  error: string;
  retry: Retry | null;
  /** Result of each page change requested in this visit, by request ID. */
  acts: Record<string, Act>;
  status: ModelStatus | null | undefined;
  mode: Mode;
  sharing: boolean;
  notice: string;
};

const PAGE = 50;
const fresh = {
  live: null,
  error: "",
  retry: null,
  notice: "",
} satisfies Partial<SessionState>;

export class Session extends Store<SessionState> {
  private run: {
    live: Live;
    payload: AskPayload;
    stop: AbortController;
  } | null = null;
  private expiry = 0;
  private statusRequest = 0;
  /** The choice made on this computer is known. After that, a choice in any window wins. */
  private settled = false;

  constructor(
    private book: Book,
    private workspace: Workspace,
    private refreshBook: () => Promise<void>,
  ) {
    super({
      ...fresh,
      history: "idle",
      turns: [],
      titles: {},
      older: "none",
      thread: saved.read(`kosh:thread:${book.setup.book_id}`, "session") ?? "",
      draft: "",
      acts: {},
      status: undefined,
      mode: readMode(book.setup.book_id),
      sharing: false,
    });
    this.set({ draft: this.savedDraft(this.get().thread) });
  }

  // Storage ---------------------------------------------------------------

  private draftKey = (thread: string) =>
    `kosh:draft:${this.book.setup.book_id}:${thread}`;
  private savedDraft = (thread: string) =>
    saved.read(this.draftKey(thread), "session") ?? "";

  setDraft = (draft: string) => {
    saved.write(this.draftKey(this.get().thread), draft, "session");
    this.set({ draft });
  };

  private show(thread: string) {
    saved.write(`kosh:thread:${this.book.setup.book_id}`, thread, "session");
    this.set({
      thread,
      draft: this.savedDraft(thread),
      error: "",
      retry: null,
    });
  }

  // Book and connection ---------------------------------------------------

  setBook(book: Book) {
    this.book = book;
  }

  async start() {
    void this.checkStatus();
    if (this.get().history === "ready" || this.get().history === "loading")
      return;
    this.set({ history: "loading", error: "" });
    try {
      const [answers, titles] = await Promise.all([
        request<Answer[]>("/answers"),
        request<Record<string, string>>("/conversation-titles").catch(
          () => ({}),
        ),
      ]);
      const known = new Set(answers.map((answer) => answer.id));
      const { thread, turns } = this.get();
      this.set({
        history: "ready",
        titles,
        older: answers.length === PAGE ? "available" : "none",
        turns: [
          ...answers.reverse(),
          ...turns.filter((turn) => !known.has(turn.id)),
        ],
      });
      // A remembered thread can have been deleted in another tab.
      if (
        thread &&
        !this.messages(thread).length &&
        !this.get().draft &&
        !this.run
      )
        this.show("");
    } catch (error) {
      this.set({
        history: "failed",
        error: error instanceof Error ? error.message : "Could not load chats.",
      });
    }
  }

  checkStatus = async () => {
    const attempt = ++this.statusRequest;
    const status = await request<ModelStatus>("/model-status").catch(
      () => null,
    );
    if (attempt !== this.statusRequest) return;
    window.clearTimeout(this.expiry);
    this.set({ status });
    if (status && !this.settled) {
      this.settled = true;
      // Another browser or an earlier visit may have chosen. A choice only this browser knows
      // moves to the server, which then holds to it as well.
      const { mode } = this.get();
      if (status.mode && status.mode !== mode) {
        saveMode(this.book.setup.book_id, status.mode);
        this.applyMode(status.mode);
      } else if (!status.mode && mode === "local") this.setMode(mode);
    }
    const expires = status?.session_expires_at;
    if (expires && status.available)
      this.expiry = window.setTimeout(
        () => {
          this.set({ status: null, sharing: false });
          void this.checkStatus();
        },
        Math.max(0, expires * 1000 - Date.now()) + 100,
      );
  };

  hosted() {
    const { status, mode, sharing } = this.get();
    const { attachment } = this.workspace.get();
    return hosted(
      status,
      mode,
      this.book,
      this.pageContext(),
      attachment?.draft,
      sharing,
    );
  }

  setMode = (mode: Mode) => {
    saveMode(this.book.setup.book_id, mode);
    this.settled = true;
    this.statusRequest += 1; // An answer already on its way describes the earlier choice.
    this.applyMode(mode);
    void connections
      .choose({ mode })
      .then(this.checkStatus)
      .catch(() =>
        this.set({
          notice:
            "Kosh couldn’t save that choice, so it holds in this browser only.",
        }),
      );
  };

  /** Another tab can change the choice, and “Local only” has to hold here as well. */
  listen() {
    const changed = (event: StorageEvent) => {
      if (event.key === null || event.key === MODE_KEY) this.followMode();
    };
    window.addEventListener("storage", changed);
    return () => window.removeEventListener("storage", changed);
  }

  private followMode() {
    const mode = readMode(this.book.setup.book_id);
    if (mode === this.get().mode) return;
    this.settled = true;
    this.applyMode(mode);
    // The other window is still telling the server.
    window.setTimeout(() => void this.checkStatus(), 500);
  }

  private applyMode(mode: Mode) {
    this.set(mode === "local" ? { mode, sharing: false } : { mode });
    // Choosing local takes effect at once, including for a question already on its way.
    if (mode === "local" && this.run?.live.hosted) void this.stop();
  }

  setSharing = (sharing: boolean) => this.set({ sharing });

  // Threads ---------------------------------------------------------------

  messages(thread = this.get().thread) {
    return this.get().turns.filter((turn) => turn.conversation_id === thread);
  }

  openThread = (thread: string) => this.show(thread);
  newThread = () => this.show("");

  loadOlder = async () => {
    const { turns, older } = this.get();
    if (older !== "available" || !turns[0]) return;
    this.set({ older: "loading" });
    try {
      const page = await request<Answer[]>(
        `/answers?limit=${PAGE}&before=${encodeURIComponent(turns[0].id)}`,
      );
      this.set({
        older: page.length === PAGE ? "available" : "none",
        turns: [...page.reverse(), ...this.get().turns],
      });
    } catch (error) {
      this.set({
        older: "available",
        error: error instanceof Error ? error.message : "Could not load chats.",
      });
    }
  };

  async rename(thread: string, title: string) {
    const result = await request<{ title: string }>(
      `/answers/${encodeURIComponent(thread)}/rename`,
      { book_id: this.book.setup.book_id, title },
    );
    this.set({ titles: { ...this.get().titles, [thread]: result.title } });
  }

  async remove(thread: string) {
    await request(`/answers/${encodeURIComponent(thread)}/delete`, {
      book_id: this.book.setup.book_id,
    });
    saved.write(this.draftKey(thread), null, "session");
    const titles = { ...this.get().titles };
    delete titles[thread];
    this.set({
      titles,
      turns: this.get().turns.filter((turn) => turn.conversation_id !== thread),
    });
    if (this.get().thread === thread) this.show("");
  }

  /** The person deleted every chat. A question on its way belongs to one of them. */
  forget() {
    void this.stop();
    const { book_id } = this.book.setup;
    for (const key of saved.keys("session"))
      if (key.startsWith(`kosh:draft:${book_id}:`))
        saved.write(key, null, "session");
    this.set({ turns: [], titles: {}, older: "none", acts: {} });
    this.show("");
  }

  // Asking ----------------------------------------------------------------

  private pageContext(): PageContext {
    const { page, attachment, instrument } = this.workspace.get();
    return {
      screen: page,
      ...(attachment?.context ?? (instrument ? { instrument } : {})),
    };
  }

  private payload(
    question: string,
    share: boolean,
    askModel: boolean,
  ): AskPayload {
    const {
      route,
      page,
      previous,
      preview,
      instrument,
      attachment,
      result,
      practice,
      order,
    } = this.workspace.get();
    const shown = page === "lab" ? onScreen(this.book, result) : null;
    const thread = this.get().thread || requestId();
    const allowed = this.hosted();
    const useModel =
      allowed.state === "on" || (share && allowed.state === "ask");
    return {
      book_id: this.book.setup.book_id,
      request_id: requestId(),
      expected_revision: this.book.setup.revision,
      question,
      as_of: this.book.as_of,
      navigation_screen: route,
      workspace: {
        route,
        previous_route: previous,
        instrument,
        // The full assistant hides the page, but what it shows is still what "this" means.
        scenario: page === "scenario" ? preview : null,
        test: shown && {
          run: shown.run,
          line: shown.line.line,
          date: shown.date,
        },
        practice:
          page === "paper"
            ? {
                account: practice?.account ?? null,
                order: practice?.order ?? null,
                instrument: order.instrument,
                side: order.side,
              }
            : null,
      },
      context: this.pageContext(),
      ...attachment?.draft,
      conversation_id: thread,
      parent_answer_id: this.messages(thread).at(-1)?.id ?? null,
      use_model: useModel,
      consent: useModel,
      confirm_synthetic_cloud_context: useModel && share,
      ask_model: useModel && askModel,
      tool_names: null,
    };
  }

  /** `share` is true only when the person approved sending this one question. */
  send = async (
    question: string,
    share = false,
    repeat?: AskPayload,
    askModel = false,
  ) => {
    const text = question.trim();
    if (this.run || text.length < 2) return;
    this.followMode();
    const payload = repeat ?? this.payload(text, share, askModel);
    const moves = this.workspace.moves;
    const live: Live = {
      id: payload.request_id,
      thread: payload.conversation_id!,
      question: text,
      label: "Looking at your question…",
      cards: [],
      hosted: payload.use_model,
      phase: "working",
    };
    const run = { live, payload, stop: new AbortController() };
    this.run = run;
    // Cleared before a first question gets its own thread, or “New chat” would bring it back.
    if (this.get().draft.trim() === text) this.setDraft("");
    if (live.thread !== this.get().thread) this.show(live.thread);
    this.set({ ...fresh, live });

    try {
      const { answer, intents } = await ask(
        payload,
        run.stop.signal,
        ({ label, card }) => {
          if (this.run !== run) return;
          run.live = {
            ...run.live,
            label: label ?? run.live.label,
            cards: card ? [...run.live.cards, card] : run.live.cards,
          };
          this.set({ live: run.live });
        },
        this.get().status?.iq_bounded_development ? 150 : 60,
      );
      if (this.run !== run) return;
      this.finish(run, answer);
      await this.act(answer, intents, moves);
    } catch (error) {
      if (this.run !== run || run.stop.signal.aborted) return;
      const answer =
        error instanceof DeliveryError
          ? await recover(payload, run.stop.signal).catch(() => undefined)
          : undefined;
      if (this.run !== run || run.stop.signal.aborted) return;
      if (answer) this.finish(run, answer);
      else if (error instanceof DeliveryError && live.hosted) {
        // A hosted call may still be running and spending, so don't offer to repeat it.
        run.live = { ...run.live, phase: "uncertain" };
        this.set({ live: run.live });
      } else this.fail(run, error);
    }
  };

  private finish(run: NonNullable<Session["run"]>, answer: Answer) {
    this.run = null;
    if (answer.book_revision !== this.book.setup.revision) {
      this.restore(run.live, "Your book changed. Ask again to use it.");
      return;
    }
    this.set({
      live: null,
      turns: this.get().turns.some((turn) => turn.id === answer.id)
        ? this.get().turns
        : [...this.get().turns, answer],
    });
    if (run.live.hosted) void this.checkStatus();
    if (answer.tools.some((tool) => tool.name === "run_strategy_comparison"))
      void this.refreshBook().catch(() => undefined);
  }

  private fail(run: NonNullable<Session["run"]>, error: unknown) {
    this.run = null;
    this.restore(
      run.live,
      error instanceof Error
        ? error.message
        : "Kosh couldn’t complete this request.",
    );
    if (this.get().thread === run.live.thread)
      this.set({
        retry: {
          question: run.live.question,
          share: run.payload.confirm_synthetic_cloud_context ?? false,
          // The same identity makes a repeat safe when the first attempt may have arrived.
          payload: error instanceof DeliveryError ? run.payload : undefined,
        },
      });
    if (run.live.hosted) void this.checkStatus();
  }

  private restore(live: Live, error: string) {
    this.set({ live: null });
    if (this.get().thread !== live.thread) {
      if (!this.savedDraft(live.thread))
        saved.write(this.draftKey(live.thread), live.question, "session");
      return;
    }
    if (!this.get().draft) this.setDraft(live.question);
    this.set({ error });
  }

  retry = () => {
    const { retry } = this.get();
    if (!retry) return;
    this.setDraft("");
    void this.send(retry.question, retry.share, retry.payload);
  };

  /** Checks again for an answer whose delivery failed. */
  recheck = async () => {
    const run = this.run;
    if (!run || run.live.phase !== "uncertain") return;
    run.live = {
      ...run.live,
      phase: "working",
      label: "Checking for a saved answer…",
    };
    this.set({ live: run.live });
    const answer = await recover(run.payload, run.stop.signal).catch(
      () => undefined,
    );
    if (this.run !== run) return;
    if (answer) return this.finish(run, answer);
    run.live = { ...run.live, phase: "uncertain" };
    this.set({ live: run.live });
  };

  stop = async () => {
    const run = this.run;
    if (!run || run.live.phase === "stopping") return;
    run.stop.abort();
    run.live = { ...run.live, phase: "stopping", label: "Stopping…" };
    this.set({ live: run.live });
    if (this.get().thread === run.live.thread && !this.get().draft)
      this.setDraft(run.live.question);
    try {
      await request(
        `/ask/${encodeURIComponent(run.live.id)}/cancel`,
        { book_id: run.payload.book_id },
        AbortSignal.timeout(5000),
      );
      const answer = await recover(run.payload).catch(() => undefined);
      if (this.run !== run) return;
      if (answer && answer.mode !== "cancelled") {
        // It finished before the stop arrived. Show it, but take no action on its behalf.
        this.finish(run, answer);
        if (this.get().draft === run.live.question) this.setDraft("");
        this.set({ notice: "That answer had already been saved." });
        return;
      }
      this.run = null;
      this.set({ live: null, notice: "Stopped. Nothing was changed." });
    } catch {
      if (this.run !== run) return;
      run.live = { ...run.live, phase: "uncertain" };
      this.set({
        live: run.live,
        notice: "Couldn’t confirm the stop. Try again.",
      });
    }
  };

  // Acting ----------------------------------------------------------------

  private async act(answer: Answer, intents: Intent[], moves: number) {
    for (const intent of intents) {
      // Never act for a thread the person left, or over a page they chose meanwhile.
      if (
        this.workspace.moves !== moves ||
        this.get().thread !== answer.conversation_id ||
        this.run
      ) {
        this.mark(intent.id, "skipped");
        continue;
      }
      this.mark(intent.id, "running");
      const done = await this.workspace.perform(intent, answer.book_revision!);
      this.mark(intent.id, done ? "done" : "failed");
    }
  }

  private mark(id: string, act: Act) {
    this.set({ acts: { ...this.get().acts, [id]: act } });
  }

  /** The person pressed a button on an older or skipped request. */
  repeat = async (intent: Intent) => {
    this.workspace.moves += 1;
    this.mark(intent.id, "running");
    const done = await this.workspace.perform(intent, this.book.setup.revision);
    this.mark(intent.id, done ? "done" : "failed");
  };

  dispose() {
    window.clearTimeout(this.expiry);
    const run = this.run;
    this.run = null;
    if (!run) return;
    run.stop.abort();
    void request(`/ask/${encodeURIComponent(run.live.id)}/cancel`, {
      book_id: run.payload.book_id,
    }).catch(() => undefined);
  }
}
