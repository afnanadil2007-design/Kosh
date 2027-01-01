import { useEffect, useRef, useState } from "react";
import { request } from "../shared/api";
import type { Source, State } from "../shared/types";
import { Notice, TaskForm } from "../shared/controls";
import { Records } from "./Records";
import { count, describe, disagreement, effect } from "./observations";

/** Nothing counts towards the book until the person has seen it here and accepted it. */
export function Review({
  state,
  source,
  back,
  onAccepted,
  onDiscarded,
}: {
  state: State;
  source: Source;
  /** What leaving without accepting is called: the typed values may still be there to change. */
  back: string;
  onAccepted: () => Promise<void>;
  onDiscarded: () => Promise<void>;
}) {
  const [partial, setPartial] = useState(false);
  const [closes, setCloses] = useState(false);
  const [error, setError] = useState("");
  const [leaving, setLeaving] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => heading.current?.focus(), [source.id]);

  const discard = async () => {
    setError("");
    setLeaving(true);
    try {
      await request(`/sources/${encodeURIComponent(source.id)}/discard`, {});
      await onDiscarded();
    } catch (cause) {
      setError((cause as Error).message);
      setLeaving(false);
    }
  };
  const typed = source.provider === "manual-entry";
  const added = source.observations.some(
    (item) => effect(state, item)?.kind === "adds",
  );
  const leave = (
    <button
      type="button"
      className="secondary"
      disabled={leaving}
      onClick={() => void discard()}
    >
      {back}
    </button>
  );
  return (
    <div className="stack">
      <header>
        <h2 ref={heading} tabIndex={-1}>
          Check before saving
        </h2>
        <p className="muted">
          {typed ? "This is what you typed." : `Read from ${source.source_id}.`}{" "}
          None of it is in your book yet.
        </p>
      </header>
      <Records state={state} source={source} effects />
      {added && (
        <p className="muted small">
          Kosh adds up different accounts.{" "}
          {typed
            ? "To update a balance that came from a file, import a newer file instead."
            : "If this file covers what you typed in, record 0 for the typed one afterwards."}
        </p>
      )}
      {source.duplicates > 0 && (
        <p className="muted">
          {count(source.duplicates, "record is", "records are")} already in your
          book and won’t be counted twice.
        </p>
      )}
      {source.warnings.length > 0 && (
        <ul className="plain-list">
          {source.warnings.map((warning) => (
            <li key={warning}>{warning}</li>
          ))}
        </ul>
      )}
      {source.conflicts.length > 0 ? (
        <>
          <Notice error>
            <p>
              <strong>
                {count(
                  source.conflicts.length,
                  "record disagrees",
                  "records disagree",
                )}{" "}
                with your book, so nothing here can be saved.
              </strong>
            </p>
            <ul className="plain-list">
              {source.conflicts.map((conflict) => (
                <li key={conflict.identity}>
                  {describe(state, conflict.incoming).title}:{" "}
                  {disagreement(conflict).join("; ")}.
                </li>
              ))}
            </ul>
            <p>Correct the file at its source, then import it again.</p>
          </Notice>
          {error && <Notice error>{error}</Notice>}
          <div className="actions">{leave}</div>
        </>
      ) : source.blocked ? (
        <>
          <Notice error>{source.blocked}</Notice>
          {error && <Notice error>{error}</Notice>}
          <div className="actions">{leave}</div>
        </>
      ) : (
        <TaskForm
          submit="Save to my book"
          beside={leave}
          onSubmit={async () => {
            if (!partial)
              throw new Error("Tick the first box once you’ve checked it.");
            await request(`/sources/${encodeURIComponent(source.id)}/approve`, {
              acknowledge_partial: partial,
              confirm_complete_closes: !!source.history_eligible && closes,
            });
            await onAccepted();
          }}
        >
          <label className="tick">
            <input
              type="checkbox"
              checked={partial}
              onChange={(event) => setPartial(event.target.checked)}
            />
            <span>
              I’ve checked these. They may not be my complete trade or cash
              history.
            </span>
          </label>
          {source.history_eligible && (
            <label className="tick">
              <input
                type="checkbox"
                checked={closes}
                onChange={(event) => setCloses(event.target.checked)}
              />
              <span>
                Work out a return for this period (optional). I confirm the
                units never changed, these are complete closing balances in
                rupees, every deposit and withdrawal is listed at the end of its
                day, and there were no other trades, fees or payouts.
              </span>
            </label>
          )}
          {error && <Notice error>{error}</Notice>}
        </TaskForm>
      )}
    </div>
  );
}
