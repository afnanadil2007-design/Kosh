import { useState } from "react";
import type { Session } from "../assistant/session";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import { Modal } from "../shared/controls";
import type { components } from "../schema";
import { differences } from "../setup/answers";
import { day } from "../ui/format";
import type { Reload } from "./Settings";

type Preview = components["schemas"]["ErasurePreview"];
type Kept = Preview["fields"][number];

const FIELDS: [Kept, string][] = [
  ["depth", "How much to explain"],
  ["interests", "What to read about first"],
  ["note", "Your note"],
];

/** What Kosh keeps about the person, how it changed, and a way to delete it. */
export function Memory({
  state,
  session,
  reload,
}: {
  state: State;
  session: Session;
  reload: Reload;
}) {
  const [forgetting, setForgetting] = useState(false);
  const [done, setDone] = useState(false);
  const { profiles } = state;
  return (
    <section
      className="panel stack-s"
      data-focus="profile.memory"
      aria-labelledby="memory"
    >
      <h2 id="memory">What Kosh remembers</h2>
      <p className="muted">
        Your answers and your chats. They stay on this computer.
      </p>
      {profiles.length > 0 && (
        <details className="more">
          <summary>How your answers changed</summary>
          <ol className="rows plain memory-history">
            {profiles.map((item, index) => {
              const before = profiles[index + 1];
              const rows = before
                ? differences(before.profile, item.profile)
                : [];
              return (
                <li key={item.id}>
                  <strong>{day(item.created_at)}</strong>
                  {item.id.startsWith("erasure_") ? (
                    <p>You deleted some answers or chats.</p>
                  ) : !before ? (
                    <p>Your first answers.</p>
                  ) : rows.length ? (
                    rows.map((row) => (
                      <p key={row.label}>
                        {row.label}: {row.before} → {row.after}
                      </p>
                    ))
                  ) : (
                    <p>Saved again without changes.</p>
                  )}
                </li>
              );
            })}
          </ol>
        </details>
      )}
      {done && (
        <p className="notice" role="status">
          Deleted. Kosh starts again from its usual settings for those.
        </p>
      )}
      <div className="actions">
        <button
          type="button"
          className="secondary"
          onClick={() => {
            setDone(false);
            setForgetting(true);
          }}
        >
          Choose what to delete
        </button>
        <a
          className="text-button"
          href="/api/companion/memory/export"
          download="kosh-memory.json"
        >
          Download a copy
        </a>
      </div>
      {forgetting && (
        <Forget
          revision={state.setup.revision}
          onClose={() => setForgetting(false)}
          onForgotten={async () => {
            session.forget();
            await reload();
            setForgetting(false);
            setDone(true);
          }}
        />
      )}
    </section>
  );
}

function Forget({
  revision,
  onClose,
  onForgotten,
}: {
  revision: number;
  onClose: () => void;
  onForgotten: () => Promise<void>;
}) {
  const [fields, setFields] = useState<Kept[]>([]);
  const [chats, setChats] = useState(false);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Earlier answers can quote a preference, so the server clears them together.
  const allChats = chats || fields.length > 0;
  const erase = async (confirm: boolean) => {
    setBusy(true);
    setError("");
    try {
      const result = await request<Preview>("/memory/erase", {
        expected_revision: revision,
        fields,
        conversations: allChats,
        confirm,
      });
      if (result.applied) await onForgotten();
      else setPreview(result);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const names = FIELDS.filter(([id]) => fields.includes(id)).map(
    ([, name]) => name,
  );
  const answers = preview?.conversations_removed ?? 0;
  return (
    <Modal
      title={preview ? "Delete these for good?" : "What should Kosh forget?"}
      onClose={onClose}
    >
      <div className="stack">
        {preview ? (
          <>
            <ul className="plain">
              {names.map((name) => (
                <li key={name}>{name}, now and in every earlier version</li>
              ))}
              <li>
                {answers
                  ? `All your chats, ${answers} ${answers === 1 ? "answer" : "answers"} in total`
                  : "Your chats. None are saved at the moment"}
              </li>
            </ul>
            <div className="notice stack-s">
              <p>
                Your records, goals, Journal, strategy tests and practice orders
                stay. A goal keeps the answers you had when you confirmed it.
              </p>
              <p>
                An older backup can still contain what you delete. If you
                restore one with Kosh on this computer, it is deleted again.
              </p>
            </div>
          </>
        ) : (
          <fieldset className="stack-s ticks">
            <legend className="sr-only">What to delete</legend>
            {FIELDS.map(([id, name]) => (
              <label key={id} className="tick">
                <input
                  type="checkbox"
                  checked={fields.includes(id)}
                  onChange={(event) =>
                    setFields(
                      event.target.checked
                        ? [...fields, id]
                        : fields.filter((field) => field !== id),
                    )
                  }
                />
                {name}
              </label>
            ))}
            <label className="tick">
              <input
                type="checkbox"
                checked={allChats}
                disabled={fields.length > 0}
                onChange={(event) => setChats(event.target.checked)}
              />
              <span>
                All your chats
                {fields.length > 0 && (
                  <small> These can quote an answer, so they go with it.</small>
                )}
              </span>
            </label>
          </fieldset>
        )}
        {error && (
          <p className="notice error" role="alert">
            {error}
          </p>
        )}
        <div className="actions">
          <button
            key={preview ? "delete" : "continue"}
            type="button"
            className={preview ? "secondary danger" : "primary"}
            disabled={busy || !allChats}
            onClick={() => void erase(!!preview)}
          >
            {preview ? (busy ? "Deleting…" : "Delete for good") : "Continue"}
          </button>
          <button
            type="button"
            className="text-button muted"
            onClick={preview ? () => setPreview(null) : onClose}
          >
            {preview ? "Back" : "Cancel"}
          </button>
        </div>
      </div>
    </Modal>
  );
}
