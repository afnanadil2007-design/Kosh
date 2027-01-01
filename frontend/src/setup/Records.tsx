import { useState } from "react";
import type { State } from "../shared/types";
import { Notice } from "../shared/controls";
import { AddRecords } from "../sources/AddRecords";
import "../sources/sources.css";

type Persona = "regular" | "irregular";
const PEOPLE: [Persona, string, string][] = [
  ["regular", "Someone who invests monthly", "Two funds, cash and a goal"],
  [
    "irregular",
    "Someone who invests now and then",
    "Two funds, one old price and a goal",
  ],
];

/** A made-up book is offered only while this one is empty, because the two never mix. */
function MadeUp({ onPick }: { onPick: (persona: Persona) => Promise<void> }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return (
    <details className="more">
      <summary>Nothing to hand? Use made-up records</summary>
      <p className="muted">
        You go through the rest of setup with them. This book then stays a
        sample, and your own records go in a separate one.
      </p>
      <div className="actions">
        {PEOPLE.map(([persona, name, detail]) => (
          <button
            key={persona}
            type="button"
            className="secondary made-up"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              setError("");
              onPick(persona)
                .catch((cause: Error) => setError(cause.message))
                .finally(() => setBusy(false));
            }}
          >
            <span>
              {name}
              <small>{detail}</small>
            </span>
          </button>
        ))}
      </div>
      {error && <Notice error>{error}</Notice>}
    </details>
  );
}

export function Records({
  state,
  refresh,
  onRecorded,
  onSample,
}: {
  state: State;
  refresh: () => Promise<State>;
  onRecorded: () => void;
  onSample: (persona: Persona) => Promise<void>;
}) {
  const empty =
    (state.setup.mode === "unselected" || state.setup.mode === "empty") &&
    !state.sources.length;
  return (
    <>
      <header>
        <h1 tabIndex={-1}>What do you own?</h1>
        <p className="muted">
          One balance from a statement is enough to begin. You can add the rest
          later, in Sources.
        </p>
      </header>
      {state.sample ? (
        <p className="notice">
          This sample already has its made-up records, so there is nothing to
          add here.
        </p>
      ) : (
        <AddRecords
          state={state}
          heading="Add records"
          instead={empty && <MadeUp onPick={onSample} />}
          refresh={async () => {
            const next = await refresh();
            if (
              next.portfolio.approved_entries > state.portfolio.approved_entries
            )
              onRecorded();
          }}
        />
      )}
    </>
  );
}
