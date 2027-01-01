import { useState } from "react";
import { request } from "../shared/api";
import type { Profile, State } from "../shared/types";
import { Choices, Field } from "../shared/controls";
import {
  CASH_USES,
  CONTRIBUTIONS,
  DEPTHS,
  differences,
  PURPOSES,
  READINGS,
} from "../setup/answers";
import { Pills } from "../ui/Pills";
import type { Reload } from "./Settings";

/** The answers from setup. Nothing changes until the person saves, and they see what will. */
export function Answers({ state, reload }: { state: State; reload: Reload }) {
  const { profile: kept, revision } = state.setup;
  // Only what was touched is held here, so an answer changed in another window isn't undone.
  const [changed, setChanged] = useState<Partial<Profile>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const answers = { ...kept, ...changed };
  const rows = differences(kept, answers);
  const edit = (next: Partial<Profile>) => {
    setError("");
    setChanged({ ...changed, ...next });
  };

  async function save() {
    setBusy(true);
    setError("");
    try {
      const proposal = await request<{ id: string }>("/memory/proposals", {
        expected_revision: revision,
        profile: answers,
      });
      await request(`/memory/proposals/${proposal.id}/approve`, {
        expected_revision: revision,
      });
      await reload();
      setChanged({});
    } catch (cause) {
      const next = await reload().catch(() => null);
      setError(
        next && next.setup.revision !== revision
          ? "This book changed in another window. Your changes are still here, so check them and save again."
          : (cause as Error).message,
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className="panel stack answers-form"
      data-focus="profile.preferences"
      aria-labelledby="your-answers"
    >
      <header>
        <h2 id="your-answers">Your answers</h2>
        <p className="muted">
          What you told Kosh when you set it up. They shape explanations and
          suggestions, never your records or goal.
        </p>
      </header>
      <Choices
        legend="How much should Kosh explain?"
        value={answers.depth}
        onChange={(depth) => edit({ depth })}
        options={DEPTHS}
      />
      <div className="rows settings-rows">
        <Pills
          legend="What brings you here?"
          hint="It decides what Kosh suggests first."
          value={answers.purpose}
          onChange={(purpose) =>
            edit({
              purpose,
              ...(purpose !== "other" && { custom_purpose: "" }),
            })
          }
          options={PURPOSES}
        >
          {answers.purpose === "other" && (
            <Field label="What is it? (optional)">
              {(props) => (
                <input
                  {...props}
                  maxLength={80}
                  value={answers.custom_purpose ?? ""}
                  onChange={(event) =>
                    edit({ custom_purpose: event.target.value })
                  }
                />
              )}
            </Field>
          )}
        </Pills>
        <Pills
          legend="Do you add money?"
          hint="The amount itself is part of your goal."
          value={answers.contribution}
          onChange={(contribution) => edit({ contribution })}
          options={CONTRIBUTIONS}
        />
        <Pills
          legend="Could some of your cash go towards a goal?"
          hint="If not, Kosh leaves all of it out of a new goal."
          value={answers.liquidity}
          onChange={(liquidity) => edit({ liquidity })}
          options={CASH_USES}
        />
        <Pills
          legend="What would you like to read about first?"
          hint="Sources lists these guides and news first."
          value={answers.interests}
          onChange={(interests) => edit({ interests })}
          options={READINGS}
        />
        <Field label="A note for yourself">
          {(props) => (
            <textarea
              {...props}
              maxLength={500}
              value={answers.note}
              onChange={(event) => edit({ note: event.target.value })}
            />
          )}
        </Field>
      </div>
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      {rows.length > 0 && (
        <div className="save-bar" role="group" aria-label="Unsaved changes">
          <dl>
            {rows.map((row) => (
              <div key={row.label}>
                <dt>{row.label}</dt>
                <dd>
                  <span className="muted">{row.before}</span>{" "}
                  <span aria-label="to">→</span> <strong>{row.after}</strong>
                </dd>
              </div>
            ))}
          </dl>
          <div className="actions">
            <button
              type="button"
              className="primary"
              disabled={busy}
              onClick={() => void save()}
            >
              {busy ? "Saving…" : "Save changes"}
            </button>
            <button
              type="button"
              className="text-button muted"
              disabled={busy}
              onClick={() => {
                setChanged({});
                setError("");
              }}
            >
              Undo
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
