import { useEffect, useState } from "react";
import { request } from "../shared/api";
import type { Plan, State } from "../shared/types";
import { Modal, Notice } from "../shared/controls";
import { GoalForm } from "./GoalForm";
import { heldOnly } from "./plan";

type Draft = { revision: number; plan: Plan | null };

/** A first goal, or a change to the one in use. A draft can wait here without changing anything. */
export default function GoalDialog({
  state,
  initial,
  refresh,
  onClose,
  onSaved,
}: {
  state: State;
  initial: Plan;
  refresh: () => Promise<void>;
  onClose: () => void;
  onSaved: () => void;
}) {
  const [plan, setPlan] = useState(() => heldOnly(initial, state));
  const [draft, setDraft] = useState<Draft | null>(null);
  const [offered, setOffered] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  // Loading a draft replaces every field, so the form starts again from it.
  const [round, setRound] = useState(0);
  useEffect(() => {
    const stop = new AbortController();
    request<Draft>("/goals/draft", undefined, stop.signal)
      .then((found) => {
        setDraft(found);
        setOffered(!!found.plan);
      })
      .catch((cause: Error) => {
        if (!stop.signal.aborted) setError(cause.message);
      });
    return () => stop.abort();
  }, []);

  const keep = async () => {
    if (!draft) return;
    setSaving(true);
    setError("");
    try {
      setDraft(
        await request<Draft>("/goals/draft", {
          expected_draft_revision: draft.revision,
          base_goal_id: state.active_goal?.id ?? null,
          plan,
        }),
      );
      setOffered(false);
      setNote(
        state.active_goal
          ? "Draft saved. Your goal hasn’t changed."
          : "Draft saved. You don’t have a goal yet.",
      );
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setSaving(false);
    }
  };
  return (
    <Modal
      wide
      title={state.active_goal ? "Change your goal" : "Set a goal"}
      onClose={onClose}
    >
      <div className="stack">
        {offered && draft?.plan && (
          <div className="notice waiting">
            <p>You saved a draft of a plan earlier.</p>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                setPlan(heldOnly(draft.plan!, state));
                setRound(round + 1);
                setOffered(false);
              }}
            >
              Continue with the draft
            </button>
          </div>
        )}
        <GoalForm
          key={round}
          state={state}
          profile={state.setup.profile}
          plan={plan}
          onChange={(next) => {
            setPlan(next);
            setNote("");
          }}
          onSaved={async () => {
            await refresh();
            onSaved();
          }}
          beside={
            <button
              type="button"
              className="secondary"
              disabled={!draft || saving}
              onClick={() => void keep()}
            >
              {saving ? "Saving…" : "Save as a draft"}
            </button>
          }
        />
        <p role="status" className={note ? "notice" : "sr-only"}>
          {note}
        </p>
        {error && <Notice error>{error}</Notice>}
      </div>
    </Modal>
  );
}
