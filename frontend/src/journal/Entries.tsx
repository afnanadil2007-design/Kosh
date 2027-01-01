import { useState } from "react";
import { Flag, PenLine, Search } from "lucide-react";
import type { Goal, State } from "../shared/types";
import { Field } from "../shared/controls";
import { dateField, day, inrWhole, time } from "../ui/format";
import { hasDraft, type Entry } from "./draft";
import {
  EVERYTHING,
  everyTag,
  shows,
  timeline,
  titleOf,
  type Filter,
} from "./finding";
import { NEW, visit } from "./place";

const FIRST = 15;
/** Fewer entries than this can be scanned by eye. */
const WORTH_SEARCHING = 5;

function Row({ entry, open }: { entry: Entry; open: boolean }) {
  return (
    <button
      type="button"
      className="entry-row"
      data-row={entry.id}
      aria-current={open || undefined}
      onClick={() => visit(entry.id)}
    >
      <strong>{titleOf(entry)}</strong>
      {entry.title && <span>{entry.text}</span>}
      <small>
        {[time(entry.created_at), ...(entry.tags ?? [])].join(" · ")}
      </small>
    </button>
  );
}

const Approved = ({ goal }: { goal: Goal }) => (
  <p className="goal-row">
    <Flag size={14} aria-hidden="true" />
    <span>
      {goal.version > 1 ? "Changed the goal" : "Approved the goal"} {goal.title}
      : {inrWhole(goal.target)} by {day(goal.target_date)}
    </span>
  </p>
);

function Find({
  entries,
  filter,
  onFilter,
}: {
  entries: Entry[];
  filter: Filter;
  onFilter: (filter: Filter) => void;
}) {
  const change = (part: Partial<Filter>) => onFilter({ ...filter, ...part });
  const tags = everyTag(entries);
  return (
    <div className="stack-s">
      <Field label="Search your entries">
        {(props) => (
          <div className="search-input">
            <Search size={16} aria-hidden="true" />
            <input
              {...props}
              type="search"
              maxLength={120}
              value={filter.words}
              onChange={(event) => change({ words: event.target.value })}
            />
          </div>
        )}
      </Field>
      <details className="filters">
        <summary>Tag and dates</summary>
        <div className="stack-s">
          {tags.length > 0 && (
            <Field label="Tag">
              {(props) => (
                <select
                  {...props}
                  value={filter.tag}
                  onChange={(event) => change({ tag: event.target.value })}
                >
                  <option value="">Any tag</option>
                  {tags.map((tag) => (
                    <option key={tag}>{tag}</option>
                  ))}
                </select>
              )}
            </Field>
          )}
          <div className="pair">
            <Field label="From">
              {(props) => (
                <input
                  {...props}
                  type="date"
                  max={filter.until || undefined}
                  value={filter.from}
                  onChange={(event) => change({ from: event.target.value })}
                />
              )}
            </Field>
            <Field label="Until">
              {(props) => (
                <input
                  {...props}
                  type="date"
                  min={filter.from || undefined}
                  value={filter.until}
                  onChange={(event) => change({ until: event.target.value })}
                />
              )}
            </Field>
          </div>
        </div>
      </details>
    </div>
  );
}

/** Everything written so far. Goal approvals sit between the entries, for context. */
export function Entries({
  state,
  open,
  filter,
  onFilter,
}: {
  state: State;
  open: string;
  filter: Filter;
  onFilter: (filter: Filter) => void;
}) {
  const [limit, setLimit] = useState(FIRST);
  const { journal: entries, goals } = state;
  const filtered = Object.values(filter).some(Boolean);
  const found = filtered
    ? entries.filter((entry) => shows(entry, filter))
    : entries;
  const moments = timeline(found, filtered ? [] : goals);
  return (
    <section className="entries-list" aria-labelledby="past-entries">
      <h2 id="past-entries" className="sr-only">
        Past entries
      </h2>
      <button
        type="button"
        className="primary new-entry"
        data-focus="journal.compose"
        onClick={() => visit(NEW)}
      >
        <PenLine size={16} aria-hidden="true" />
        {hasDraft(state.setup.book_id) ? "Continue your draft" : "New entry"}
      </button>
      {(entries.length >= WORTH_SEARCHING || filtered) && (
        <Find entries={entries} filter={filter} onFilter={onFilter} />
      )}
      {filtered && (
        <p className="found" role="status">
          {found.length === 1 ? "1 entry" : `${found.length || "No"} entries`}
          <button
            type="button"
            className="text-button"
            onClick={() => onFilter(EVERYTHING)}
          >
            Show everything
          </button>
        </p>
      )}
      {!entries.length && (
        <p className="muted small">
          Your entries will be listed here by date, between the changes you make
          to your goal.
        </p>
      )}
      <ol className="timeline">
        {moments.slice(0, limit).map((moment, index) => {
          const { at, entry, goal } = moment;
          const date = day(at);
          const before = moments[index - 1];
          return (
            <li key={(entry ?? goal)!.id}>
              {(!before || day(before.at) !== date) && (
                <h3>
                  <time dateTime={dateField(at)}>{date}</time>
                </h3>
              )}
              {entry && <Row entry={entry} open={entry.id === open} />}
              {goal && <Approved goal={goal} />}
            </li>
          );
        })}
      </ol>
      {moments.length > limit && (
        <button
          type="button"
          className="text-button"
          onClick={() => setLimit(limit + FIRST)}
        >
          Show older
        </button>
      )}
    </section>
  );
}
