import { useState } from "react";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import { Field, Notice, TaskForm } from "../shared/controls";
import type { components } from "../schema";
import { useLatest } from "../app/useLatest";
import { download } from "../ui/download";
import { day, inr, inrWhole, time } from "../ui/format";
import { hasDraft, keepDraft, type Entry } from "./draft";
import { titleOf } from "./finding";
import { visit } from "./place";

type Reflection = components["schemas"]["JournalReflection"];

const moment = (value: string) => `${day(value)}, ${time(value)}`;

/** What the entry kept a copy of, beside the same thing today. */
function Since({ state, entry }: { state: State; entry: Entry }) {
  const total = entry.portfolio_snapshot?.known_subtotal;
  const goal =
    entry.goal_snapshot ??
    state.goals.find((item) => item.id === entry.goal_id);
  if (!total && !goal) return null;
  const now = state.active_goal;
  const today = state.portfolio.known_subtotal;
  const rows: [string, string, string][] = [];
  if (total)
    rows.push([
      "Recorded total",
      `${inr(total.value)}, ${day(total.as_of)}`,
      `${inr(today.value)}, ${day(today.as_of)}`,
    ]);
  if (goal && now?.id === goal.id)
    rows.push(["Goal", `${goal.title}, ${inrWhole(goal.target)}`, "The same"]);
  else if (goal)
    rows.push(
      ["Goal", goal.title, now?.title ?? "None"],
      ["Target", inrWhole(goal.target), now ? inrWhole(now.target) : "None"],
      ["By", day(goal.target_date), now ? day(now.target_date) : "None"],
      ["Each month", inr(goal.monthly), now ? inr(now.monthly) : "None"],
    );
  return (
    <div className="stack-s">
      <h3 id="since">Then and now</h3>
      <div
        className="table-wrap"
        role="region"
        aria-labelledby="since"
        tabIndex={0}
      >
        <table>
          <thead>
            <tr>
              <td />
              <th scope="col">When you wrote it</th>
              <th scope="col">Now</th>
            </tr>
          </thead>
          <tbody>
            {rows.map(([label, then, current]) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                <td>{then}</td>
                <td>{current}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Test({
  state,
  id,
  onOpen,
}: {
  state: State;
  id: string;
  onOpen: () => void;
}) {
  const run = state.runs.find((item) => item.id === id && item.report);
  return run ? (
    <p>
      About your test of {run.report!.rule}, {moment(run.created_at)}.{" "}
      <button type="button" className="text-button" onClick={onOpen}>
        Open it
      </button>
    </p>
  ) : (
    <p className="muted small">
      The strategy test linked here is no longer saved.
    </p>
  );
}

/** Puts an earlier entry beside this one. The server checks that both still say this. */
function Compare({ entry, earlier }: { entry: Entry; earlier: Entry[] }) {
  const [id, setId] = useState("");
  const other = earlier.find((item) => item.id === id);
  const { result, error, current } = useLatest<Reflection>(
    other ? [entry.revision, other.id, other.revision].join() : null,
    (signal) =>
      request(
        `/journal/${entry.id}/reflection`,
        {
          expected_revision: entry.revision,
          related: { id: other!.id, revision: other!.revision },
        },
        signal,
      ),
  );
  const quote = current && result?.sources[1];
  return (
    <section className="stack-s" aria-labelledby="look-back">
      <h3 id="look-back">Look back</h3>
      <Field label="Read this beside an earlier entry">
        {(props) => (
          <select
            {...props}
            value={other ? id : ""}
            onChange={(event) => setId(event.target.value)}
          >
            <option value="">Choose one</option>
            {earlier.map((item) => (
              <option key={item.id} value={item.id}>
                {day(item.created_at)}: {titleOf(item).slice(0, 60)}
              </option>
            ))}
          </select>
        )}
      </Field>
      {error && <Notice error>{error}</Notice>}
      {quote && other && (
        <div className="stack-s" role="status">
          <blockquote>
            <p>
              {quote.quote}
              {quote.quote.length < other.text.length && "…"}
            </p>
            <cite>{moment(quote.created_at)}</cite>
          </blockquote>
          <p>{result.question}</p>
          <button
            type="button"
            className="text-button"
            onClick={() => visit(other.id)}
          >
            Open the earlier entry
          </button>
        </div>
      )}
    </section>
  );
}

export function Reading({
  state,
  entry,
  onOpenTest,
  onDeleted,
}: {
  state: State;
  entry: Entry;
  onOpenTest: (run: string) => void;
  onDeleted: () => Promise<void>;
}) {
  const book = state.setup.book_id;
  const [deleting, setDeleting] = useState(false);
  const [unsaved, setUnsaved] = useState(() => hasDraft(book, entry));
  const earlier = state.journal.filter(
    (item) => Date.parse(item.created_at) < Date.parse(entry.created_at),
  );
  const when = (
    <time dateTime={entry.created_at}>{moment(entry.created_at)}</time>
  );
  return (
    <article className="panel stack reading" aria-label="Open entry">
      <header>
        <h2 tabIndex={-1}>{entry.title || when}</h2>
        <p className="muted small">
          {entry.title && when}
          {entry.updated_at &&
            `${entry.title ? ", changed" : "Changed"} ${moment(entry.updated_at)}`}
        </p>
      </header>
      {unsaved && (
        <div className="notice waiting">
          <p>You have changes here that aren’t saved.</p>
          <div className="actions">
            <button
              type="button"
              className="text-button"
              onClick={() => {
                keepDraft(book, entry, null);
                setUnsaved(false);
              }}
            >
              Discard them
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => visit(`${entry.id}/edit`)}
            >
              Continue
            </button>
          </div>
        </div>
      )}
      <p className="entry-text">{entry.text}</p>
      {!!entry.tags?.length && (
        <ul className="tags" aria-label="Tags">
          {entry.tags.map((tag) => (
            <li key={tag} className="tag">
              {tag}
            </li>
          ))}
        </ul>
      )}
      {entry.experiment_id && (
        <Test
          state={state}
          id={entry.experiment_id}
          onOpen={() => onOpenTest(entry.experiment_id!)}
        />
      )}
      <Since state={state} entry={entry} />
      {earlier.length > 0 && <Compare entry={entry} earlier={earlier} />}
      {deleting ? (
        <div className="notice">
          <TaskForm
            submit="Delete it"
            pending="Deleting…"
            beside={
              <button
                type="button"
                className="secondary"
                onClick={() => setDeleting(false)}
              >
                Keep it
              </button>
            }
            onSubmit={async () => {
              await request(`/journal/${entry.id}/delete`, {
                expected_revision: entry.revision,
              });
              await onDeleted();
            }}
          >
            <p>
              This deletes the entry from this book for good. Files you
              downloaded and backups you made earlier still contain it.
            </p>
          </TaskForm>
        </div>
      ) : (
        <div className="actions">
          <button
            type="button"
            className="secondary"
            onClick={() => visit(`${entry.id}/edit`)}
          >
            Edit
          </button>
          <button
            type="button"
            className="text-button"
            onClick={() => download("kosh-private-entry.json", entry)}
          >
            Download
          </button>
          <button
            type="button"
            className="text-button danger"
            onClick={() => setDeleting(true)}
          >
            Delete
          </button>
        </div>
      )}
    </article>
  );
}
