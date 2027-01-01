import { useRef, useState, type FormEvent } from "react";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import { Field, Notice } from "../shared/controls";
import { day, inr, time } from "../ui/format";
import {
  blank,
  isWritten,
  keepDraft,
  LONGEST,
  matches,
  readDraft,
  tagProblem,
  tagsOf,
  type Draft,
  type Entry,
} from "./draft";
import { everyTag } from "./finding";
import { back } from "./place";

const nameOfRun = (state: State, id: string) => {
  const run = state.runs.find((item) => item.id === id);
  return run?.report
    ? `${run.report.rule}, ${day(run.created_at)}, ${time(run.created_at)}`
    : "a test that is no longer saved";
};

/** Openings that fit what is in the book, for someone looking at an empty page. */
function openings(state: State) {
  return [
    ...(state.active_goal ? ["Why this goal, and why now?"] : []),
    ...(state.runs.some((run) => run.report)
      ? ["What surprised me in my last test?"]
      : []),
    "What would change my mind?",
    "What am I still unsure about?",
  ].slice(0, 3);
}

function Tags({
  value,
  known,
  error,
  onChange,
}: {
  value: string;
  known: string[];
  error: string;
  onChange: (value: string) => void;
}) {
  return (
    <div className="stack-s">
      <Field label="Tags" hint="Separate them with commas." error={error}>
        {(props) => (
          <input
            {...props}
            value={value}
            maxLength={260}
            onChange={(event) => onChange(event.target.value)}
          />
        )}
      </Field>
      {known.length > 0 && (
        <div className="shortcuts" role="group" aria-label="Tags you use">
          {known.map((tag) => (
            <button
              key={tag}
              type="button"
              onClick={() =>
                onChange(
                  `${value.trim().replace(/,$/, "")}, ${tag}`.replace(
                    /^, /,
                    "",
                  ),
                )
              }
            >
              {tag}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

/** What a new entry keeps a copy of, so that it can later show what has changed. */
function Keep({
  state,
  draft,
  onChange,
}: {
  state: State;
  draft: Draft;
  onChange: (change: Partial<Draft>) => void;
}) {
  const total = state.portfolio.known_subtotal;
  const goal = state.active_goal;
  const ticks = [
    ...(total.value === null
      ? []
      : [
          {
            label: "Your recorded total",
            detail: `${inr(total.value)}, ${day(total.as_of)}`,
            checked: draft.figures,
            set: (on: boolean) => onChange({ figures: on }),
          },
        ]),
    ...(goal
      ? [
          {
            label: "Your goal",
            detail: goal.title,
            checked: draft.goal === goal.id,
            set: (on: boolean) => onChange({ goal: on ? goal.id : "" }),
          },
        ]
      : []),
  ];
  if (!ticks.length) return null;
  return (
    <fieldset className="stack-s">
      <legend className="label">Keep a copy with this entry</legend>
      <div className="kept">
        {ticks.map(({ label, detail, checked, set }) => (
          <label key={label} className="tick">
            <input
              type="checkbox"
              checked={checked}
              onChange={(event) => set(event.target.checked)}
            />
            <span>
              {label} <small>{detail}</small>
            </span>
          </label>
        ))}
      </div>
      <p className="muted small">
        Later, the entry can show you what has changed since.
      </p>
    </fieldset>
  );
}

/** Links the test someone came here to write about, unless the draft is already about another. */
function start(state: State, entry: Entry | undefined, test: string) {
  const draft = readDraft(state.setup.book_id, entry);
  return test && !entry && (!draft.test || !isWritten(draft))
    ? { ...draft, test }
    : draft;
}

export function Composer({
  state,
  entry,
  test,
  reload,
  onSaved,
}: {
  state: State;
  /** The saved entry being changed. Left out for a new one. */
  entry?: Entry;
  /** The strategy test the person came here to write about. */
  test: string;
  reload: () => Promise<State>;
  onSaved: (id: string) => void;
}) {
  const book = state.setup.book_id;
  const [draft, setDraft] = useState(() => start(state, entry, test));
  const [cleared, setCleared] = useState<Draft | null>(null);
  const [kept, setKept] = useState(true);
  const [missing, setMissing] = useState(false);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const writing = useRef<HTMLTextAreaElement>(null);
  const tags = tagsOf(draft);
  const badTags = tagProblem(tags);
  const written = entry ? !matches(entry, draft) : isWritten(draft);
  const newer =
    entry && entry.revision !== draft.revision && !matches(entry, draft)
      ? entry
      : null;
  const left = LONGEST - draft.text.length;
  const runs = entry ? [] : state.runs.filter((run) => run.report);

  const replace = (next: Draft) => {
    setDraft(next);
    setKept(keepDraft(book, entry, next));
  };
  const change = (part: Partial<Draft>) => {
    replace({ ...draft, ...part });
    setCleared(null);
    setMissing(false);
  };

  async function send() {
    const words = { title: draft.title.trim(), text: draft.text, tags };
    // A new entry may have been saved already, if only the server's answer was lost.
    const id = entry?.id ?? `journal-${draft.request}`;
    const saved = entry ?? state.journal.find((item) => item.id === id);
    try {
      await (saved
        ? request(`/journal/${id}/edit`, {
            ...words,
            expected_revision: entry ? draft.revision : saved.revision,
          })
        : request("/journal", {
            ...words,
            goal_id: draft.goal || null,
            experiment_id: draft.test || null,
            include_snapshot: draft.figures,
            request_id: draft.request,
          }));
    } catch (cause) {
      const now = await reload().catch(() => null);
      const stored = now?.journal.find((item) => item.id === id);
      if (!stored || !matches(stored, draft)) throw cause;
    }
    return id;
  }
  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || newer || badTags) return;
    if (draft.text.trim().length < 2) {
      setMissing(true);
      writing.current?.focus();
      return;
    }
    setBusy(true);
    setError("");
    try {
      const id = await send();
      keepDraft(book, entry, null);
      onSaved(id);
    } catch (cause) {
      setError(
        `${cause instanceof Error ? cause.message : "It couldn’t be saved."} What you wrote is still here.`,
      );
      setBusy(false);
    }
  }

  return (
    <form
      className="panel stack entry-form"
      aria-label={entry ? "Change this entry" : "New entry"}
      data-focus="journal.compose"
      onSubmit={(event) => void save(event)}
    >
      {test && !entry && draft.test !== test && (
        <div className="notice waiting">
          <p>This draft is about {nameOfRun(state, draft.test)}.</p>
          <button
            type="button"
            className="text-button"
            onClick={() => change({ test })}
          >
            Link the test you just opened instead
          </button>
        </div>
      )}
      {newer && (
        <div className="notice stack-s" role="alert">
          <p>
            This entry was changed in another window after you started. The
            saved version now says:
          </p>
          <blockquote>{newer.text}</blockquote>
          <div className="actions">
            <button
              type="button"
              className="secondary"
              onClick={() => change({ revision: newer.revision })}
            >
              Keep my version
            </button>
            <button
              type="button"
              className="secondary"
              onClick={() => {
                keepDraft(book, entry, null);
                back(newer.id);
              }}
            >
              Use the saved version
            </button>
          </div>
        </div>
      )}
      <div className="writing">
        <input
          aria-label="Title, optional"
          placeholder="Title, if you like"
          maxLength={100}
          value={draft.title}
          onChange={(event) => change({ title: event.target.value })}
        />
        <textarea
          ref={writing}
          rows={9}
          aria-label="What did you notice or decide?"
          aria-invalid={missing || undefined}
          aria-describedby={missing ? "write-first" : undefined}
          placeholder="What did you notice or decide?"
          maxLength={LONGEST}
          value={draft.text}
          onChange={(event) => change({ text: event.target.value })}
        />
      </div>
      {missing && (
        <p id="write-first" className="small wrong" role="alert">
          Write a few words first.
        </p>
      )}
      {left < 300 && (
        <p className="muted small">{left} characters left in this entry.</p>
      )}
      {!entry && !isWritten(draft) && (
        <div
          className="shortcuts openings"
          role="group"
          aria-label="Ways to start"
        >
          {openings(state).map((title) => (
            <button
              key={title}
              type="button"
              onClick={() => {
                change({ title });
                writing.current?.focus();
              }}
            >
              {title}
            </button>
          ))}
        </div>
      )}
      {!entry && <Keep state={state} draft={draft} onChange={change} />}
      <details className="more" open={!!draft.test || undefined}>
        <summary>
          {runs.length ? "Tags and a strategy test" : "Add tags"}
        </summary>
        <div className="stack">
          {runs.length > 0 && (
            <Field label="A strategy test this is about">
              {(props) => (
                <select
                  {...props}
                  value={draft.test}
                  onChange={(event) => change({ test: event.target.value })}
                >
                  <option value="">None</option>
                  {runs.map((run) => (
                    <option key={run.id} value={run.id}>
                      {nameOfRun(state, run.id)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          )}
          <Tags
            value={draft.tags}
            known={everyTag(state.journal)
              .filter((tag) => !tags.includes(tag))
              .slice(0, 6)}
            error={badTags}
            onChange={(value) => change({ tags: value })}
          />
        </div>
      </details>
      {error && <Notice error>{error}</Notice>}
      <div className="actions entry-foot">
        <button className="primary" disabled={busy || !!newer}>
          {busy ? "Saving…" : entry ? "Save changes" : "Save entry"}
        </button>
        {entry ? (
          <button
            type="button"
            className="secondary"
            onClick={() => back(entry.id)}
          >
            Stop editing
          </button>
        ) : (
          written && (
            <button
              type="button"
              className="text-button"
              onClick={() => {
                setCleared(draft);
                replace(blank());
                writing.current?.focus();
              }}
            >
              Clear
            </button>
          )
        )}
        <p className="muted small">
          {cleared ? (
            <>
              Cleared.{" "}
              <button
                type="button"
                className="text-button"
                onClick={() => change(cleared)}
              >
                Undo
              </button>
            </>
          ) : !kept ? (
            "This browser can’t keep a draft, so save before you leave."
          ) : (
            written && "Draft kept in this tab."
          )}
        </p>
      </div>
    </form>
  );
}
