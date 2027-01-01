import type { components } from "../schema";
import { saved } from "../app/store";
import type { ExploreContext, PageContext, State } from "../shared/types";

export type ModelStatus = components["schemas"]["ModelAvailability"];
export type Mode = "auto" | "local";

/**
 * The choice belongs to this computer, so the server keeps it across books, ports and restarts. The
 * browser keeps a copy, which holds at once in every open window and before the server answers.
 */
export const MODE_KEY = "kosh:ai-mode";
const oldKey = (book: string) => `${MODE_KEY}:${book}`;
export const readMode = (book: string): Mode =>
  saved.read(MODE_KEY) === "local" || saved.read(oldKey(book)) === "local"
    ? "local"
    : "auto";
export const saveMode = (book: string, mode: Mode) => {
  saved.write(oldKey(book), null);
  saved.write(MODE_KEY, mode === "local" ? mode : null);
};

/** Whether this question may leave the computer, and the reason shown to the person. */
export type Hosted = {
  /** off: not possible now. ask: possible with permission. on: already approved. */
  state: "off" | "ask" | "on";
  label: string;
  reason: string;
  /** Set only when the connection itself is the reason, so its colour is never shown for another. */
  connection?: ModelStatus["connection"];
};

export function hosted(
  status: ModelStatus | null | undefined,
  mode: Mode,
  state: State,
  context: PageContext,
  draft: ExploreContext | undefined,
  sharing: boolean,
): Hosted {
  const off = (label: string, reason: string): Hosted => ({
    state: "off",
    label,
    reason,
  });
  if (status === undefined)
    return off("Checking…", "Checking the AI connection…");
  if (mode === "local")
    return off(
      "Local only",
      "You chose to keep every question on this computer.",
    );
  if (status === null)
    return off("Local", "Kosh couldn’t check the AI connection.");

  const bounded = status.iq_bounded_development === true;
  const reachable = bounded
    ? status.available
    : ["ready", "provider_timeout", "provider_error"].includes(status.status);
  if (!reachable) {
    const { connection } = status;
    return { ...off(connection.label, connection.detail), connection };
  }

  if (status.provider.startsWith("Groq")) {
    if (!state.sample)
      return off(
        "Local",
        "Hosted answers work only in the fictional sample book. Your own book stays on this computer.",
      );
    const run = state.runs.find((item) => item.id === context.experiment_id);
    const imported = !!context.experiment_id && !run?.report?.synthetic;
    const local =
      imported ||
      (bounded &&
        (context.screen === "journal" ||
          !!context.article_id ||
          !!context.paper_order_id ||
          !!context.experiment_id));
    if (local) return off("Local", "What you selected stays on this computer.");
  }
  const goalDraft =
    bounded &&
    draft?.scenario_draft?.kind === "goal" &&
    !draft.scenario_pending;
  if (draft && !goalDraft)
    return off("Local", "An unsaved exploration is explained locally.");

  if (status.synthetic_session_consent || sharing)
    return {
      state: "on",
      label: "AI on",
      reason: "Open questions may use the hosted model you turned on.",
    };
  return {
    state: "ask",
    label: "Local first",
    reason:
      "Kosh answers here when it can, and asks before sharing a question with the hosted model.",
  };
}
