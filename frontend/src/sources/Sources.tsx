import { useStore } from "../app/store";
import { workspace, type SourcesPart } from "../app/workspace";
import type { State } from "../shared/types";
import type { Ask } from "../overview/Overview";
import { day } from "../ui/format";
import { Segmented } from "../ui/Segmented";
import { AddRecords } from "./AddRecords";
import { Documents } from "./Documents";
import { count, gaps, PROVIDERS } from "./observations";
import { Records } from "./Records";
import { Research } from "./Research";
import "./sources.css";

const parts = [
  ["records", "Records"],
  ["documents", "Documents"],
  ["research", "Research"],
] as const;
const about: Record<SourcesPart, string> = {
  records: "Your balances. Every figure in Kosh comes from these.",
  documents: "Files you can search and quote. They never change a balance.",
  research: "Dated news and guides about what you hold.",
};

/** A book holds made-up records or real ones, never both, so a sample can't be added to. */
function OwnBook({ state }: { state: State }) {
  const sample = state.setup.mode === "sample";
  return (
    <section
      className="panel stack"
      aria-labelledby="own-book"
      data-focus="sources.add"
    >
      <h2 id="own-book">Adding your own records</h2>
      <p className="muted">
        {sample
          ? "This book is a sample with made-up investments. Your own records go in a separate book, so the two can never mix."
          : "This book uses an older record format that can’t take new imports. Start a separate book to add more."}
      </p>
      <details className="more">
        <summary>How to start your own book</summary>
        <p className="muted small">
          Stop Kosh, then start it again with a new folder. Kosh opens an empty
          book there, and this one stays as it is.
        </p>
        <code className="command">
          ./scripts/serve.sh --data .local/my-kosh-book --port 8870
        </code>
      </details>
    </section>
  );
}

function InBook({ state, open }: { state: State; open: boolean }) {
  const accepted = state.sources.filter((item) => item.status === "approved");
  return (
    <section
      className="panel stack"
      aria-labelledby="in-book"
      data-focus="sources.records"
    >
      <h2 id="in-book">In your book</h2>
      {accepted.length ? (
        <ul className="rows">
          {accepted.map((source) => (
            <li key={source.id}>
              <details className="source" open={open && accepted.length === 1}>
                <summary>
                  <span>
                    {source.source_id}
                    <small>
                      {PROVIDERS[source.provider] ?? source.provider},{" "}
                      {count(source.observations.length, "record")}, added{" "}
                      {day(source.created_at)}
                    </small>
                  </span>
                </summary>
                <Records state={state} source={source} />
                <p className="muted small">
                  Account “{source.account_id}”. File fingerprint{" "}
                  <code>{source.source_hash.slice(0, 12)}</code>, which would
                  change if the file did.
                </p>
              </details>
            </li>
          ))}
        </ul>
      ) : (
        <p className="muted">
          Nothing yet. One dated balance is enough to begin.
        </p>
      )}
    </section>
  );
}

function Missing({ state, onAsk }: { state: State; onAsk: Ask }) {
  const list = gaps(state);
  if (!list.length) return null;
  return (
    <section className="panel stack" aria-labelledby="missing">
      <h2 id="missing">Not recorded</h2>
      <ul className="rows gaps">
        {list.map((gap) => (
          <li key={gap.title}>
            <strong>{gap.title}</strong>
            <p className="muted small">{gap.detail}</p>
          </li>
        ))}
      </ul>
      <button
        type="button"
        className="text-button"
        onClick={() => onAsk({}, "What information is missing?")}
      >
        Ask what this affects
      </button>
    </section>
  );
}

export default function Sources({
  state,
  refresh,
  onAsk,
}: {
  state: State;
  refresh: () => Promise<void>;
  onAsk: Ask;
}) {
  const { sources: part } = useStore(workspace);
  const own = state.setup.mode === "import" || state.setup.mode === "empty";
  return (
    <div className="sources-page">
      <header className="explore-head">
        <Segmented
          label="Part of Sources"
          options={parts}
          value={part}
          onChange={(next) => workspace.set({ sources: next })}
        />
        <p className="muted">{about[part]}</p>
      </header>
      {part === "records" && (
        <div className="split">
          <div className="stack">
            {own && (
              <AddRecords
                state={state}
                refresh={refresh}
                heading="Add records"
              />
            )}
            <InBook state={state} open={!own} />
          </div>
          <div className="stack">
            <Missing state={state} onAsk={onAsk} />
            {!own && <OwnBook state={state} />}
          </div>
        </div>
      )}
      {part === "documents" && <Documents bookId={state.setup.book_id} />}
      {part === "research" && <Research state={state} onAsk={onAsk} />}
    </div>
  );
}
