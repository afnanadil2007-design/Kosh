import { Store } from "../app/store";
import { load, request } from "../shared/api";
import type { Plan, Profile, Setup } from "../shared/types";

type Answers = { profile: Profile; plan: Plan };
type State = Answers & { saving: boolean; saved: boolean; error: string };

const answersIn = (setup: Setup): Answers => ({
  profile: setup.profile,
  plan: setup.draft,
});
const text = ({ profile, plan }: Answers) => JSON.stringify([profile, plan]);

/**
 * The answers given during setup, saved shortly after each change.
 *
 * Writes go one at a time, and each says which version of the book it was based on. If another
 * window saved first, the write is refused and the person chooses whether to load those answers.
 */
export class SetupDraft extends Store<State> {
  private written: string;
  private queue: Promise<unknown> = Promise.resolve();
  private timer = 0;

  constructor(private book: Setup) {
    super({ ...answersIn(book), saving: false, saved: true, error: "" });
    this.written = text(this.get());
  }

  /** The furthest step reached. Going back to look at an answer doesn't change it. */
  get step() {
    return this.book.step;
  }

  edit(change: Partial<Answers>) {
    this.set({ ...change, saved: false });
    window.clearTimeout(this.timer);
    this.timer = window.setTimeout(
      () => void this.save().catch(() => undefined),
      350,
    );
  }

  /** Saves what is on screen and, if asked, moves on to a later step. */
  save(step = 0): Promise<Setup> {
    window.clearTimeout(this.timer);
    const run = this.queue.then(async () => {
      // Someone may keep typing while a save is on its way, so this repeats until all is saved.
      for (;;) {
        const answers = this.get();
        const key = text(answers);
        const next = Math.max(step, this.book.step);
        if (key === this.written && next === this.book.step) break;
        this.set({ saving: true, error: "" });
        this.book = await request<Setup>("/setup", {
          expected_revision: this.book.revision,
          step: next,
          profile: answers.profile,
          draft: answers.plan,
        });
        this.written = key;
      }
      this.set({ saving: false, saved: true });
      return this.book;
    });
    this.queue = run.catch((cause: Error) =>
      this.set({ saving: false, saved: false, error: cause.message }),
    );
    return run;
  }

  /** Takes in a newer version of the book, such as after records were accepted. */
  adopt(setup: Setup) {
    if (setup.revision <= this.book.revision) return;
    const incoming = text(answersIn(setup));
    const edited = text(this.get()) !== this.written;
    // Another window changed the answers too. Keeping the old version number here means the next
    // save is refused, instead of quietly replacing what was entered there.
    if (edited && incoming !== this.written) return;
    this.book = setup;
    this.written = incoming;
    if (!edited) this.set({ ...answersIn(setup), saved: true, error: "" });
  }

  /** Gives up what is on screen for the answers that were saved last. */
  async reload() {
    window.clearTimeout(this.timer);
    await this.queue;
    const { setup } = await load();
    this.book = setup;
    this.written = text(answersIn(setup));
    this.set({ ...answersIn(setup), saving: false, saved: true, error: "" });
  }

  listen() {
    const leaving = (event: BeforeUnloadEvent) => {
      if (!this.get().saved) event.preventDefault();
    };
    const hidden = () => {
      if (document.visibilityState === "hidden" && !this.get().saved)
        void this.save().catch(() => undefined);
    };
    window.addEventListener("beforeunload", leaving);
    document.addEventListener("visibilitychange", hidden);
    return () => {
      window.clearTimeout(this.timer);
      window.removeEventListener("beforeunload", leaving);
      document.removeEventListener("visibilitychange", hidden);
    };
  }
}
