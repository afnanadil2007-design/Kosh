import { useState } from "react";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import { Field, Notice, TaskForm } from "../shared/controls";
import { FilePick } from "../ui/FilePick";
import { day, naming } from "../ui/format";

const COLUMNS = "date,instrument,open,close";
const LIMIT = 2_000_000;

type Prices = { text: string; days: string[]; closed: string[] };

/** Reads the trading days a file covers, and the weekdays between them that it leaves out. */
function read(text: string): Prices {
  const [head, ...rows] = text.trim().split(/\r?\n/);
  if (head?.trim() !== COLUMNS)
    throw new Error(`The first line has to read ${COLUMNS}.`);
  const days = [
    ...new Set(rows.map((row) => row.split(",")[0]!.trim())),
  ].sort();
  if (days.length < 2 || days.some((date) => !/^\d{4}-\d{2}-\d{2}$/.test(date)))
    throw new Error("Each row has to start with a date such as 2026-04-01.");
  const known = new Set(days);
  const closed: string[] = [];
  const end = Date.parse(days.at(-1)!);
  for (let at = Date.parse(days[0]!); at < end; at += 86_400_000) {
    const date = new Date(at);
    const text = date.toISOString().slice(0, 10);
    if (date.getUTCDay() % 6 && !known.has(text)) closed.push(text);
  }
  return { text, days, closed };
}

async function contents(file: File) {
  if (file.size > LIMIT) throw new Error("Choose a file under 2 MB.");
  return file.text();
}

/**
 * Kosh never downloads prices or guesses a calendar. The person supplies the file and confirms
 * where it came from, which days the market was closed and that nothing was split or merged.
 */
export function PriceImport({
  state,
  onSaved,
}: {
  state: State;
  onSaved: (id: string) => Promise<void>;
}) {
  const [loaded, setLoaded] = useState<(Prices & { name: string }) | null>(
    null,
  );
  const [error, setError] = useState("");
  const [form, setForm] = useState({ name: "", source: "", rights: "" });
  const [sure, setSure] = useState({ closed: false, actions: false });
  const field = (key: keyof typeof form, label: string, hint?: string) => (
    <Field label={label} hint={hint}>
      {(props) => (
        <input
          {...props}
          required
          value={form[key]}
          onChange={(event) => setForm({ ...form, [key]: event.target.value })}
        />
      )}
    </Field>
  );
  return (
    <div className="stack">
      <p className="muted">
        Use a CSV of daily prices you are allowed to use. Its first line reads{" "}
        <code>{COLUMNS}</code>, and it stays on this computer.
      </p>
      {state.portfolio.holdings.length > 0 && (
        <details className="more">
          <summary>How to write each investment</summary>
          <dl className="facts small-facts">
            {state.portfolio.holdings.map((item) => (
              <div key={item.instrument}>
                <dt>{naming(item.instrument, item.name).name}</dt>
                <dd>
                  <code>{item.instrument}</code>
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}
      <FilePick
        label="Choose a price file"
        hint="CSV, up to 2 MB"
        accept=".csv,text/csv"
        chosen={loaded?.name}
        onPick={(file) => {
          setLoaded(null);
          setError("");
          setSure({ closed: false, actions: false });
          void contents(file)
            .then((text) => setLoaded({ name: file.name, ...read(text) }))
            .catch((cause: Error) => setError(cause.message));
        }}
      />
      {error && <Notice error>{error}</Notice>}
      {loaded && (
        <TaskForm
          submit="Save these prices"
          onSubmit={async () => {
            if (!sure.actions || (loaded.closed.length && !sure.closed))
              throw new Error("Tick each statement once you have checked it.");
            const saved = await request<{ id: string }>("/datasets", {
              csv: loaded.text,
              manifest: {
                id: form.name.trim(),
                revision: `${loaded.days[0]} to ${loaded.days.at(-1)}`,
                source_url: form.source.trim(),
                license: form.rights.trim(),
                calendar:
                  "Days in the file, with the closed days confirmed by the person who added it",
                adjustment: "unadjusted-actions-attested-none",
                actions_complete: true,
                synthetic: false,
                currency: "INR",
                captured_at: new Date().toISOString(),
                sessions: loaded.days,
              },
            });
            await onSaved(saved.id);
          }}
        >
          <p role="status">
            {loaded.days.length} days, {day(loaded.days[0])} to{" "}
            {day(loaded.days.at(-1))}.
          </p>
          {field("name", "Name", "Something you will recognise later.")}
          {field(
            "source",
            "Where it came from",
            "A web address or a file name.",
          )}
          {field(
            "rights",
            "Why you may use it",
            "For example, your own download.",
          )}
          {loaded.closed.length > 0 && (
            <label className="tick">
              <input
                type="checkbox"
                checked={sure.closed}
                onChange={(event) =>
                  setSure({ ...sure, closed: event.target.checked })
                }
              />
              <span>
                The market was closed on the {loaded.closed.length} weekdays
                missing from this file:{" "}
                {loaded.closed.slice(0, 6).map(day).join(", ")}
                {loaded.closed.length > 6 &&
                  ` and ${loaded.closed.length - 6} more`}
                .
              </span>
            </label>
          )}
          <label className="tick">
            <input
              type="checkbox"
              checked={sure.actions}
              onChange={(event) =>
                setSure({ ...sure, actions: event.target.checked })
              }
            />
            <span>
              Prices are unadjusted, and none of these investments had a split,
              bonus or merger in this period. Kosh can’t replay those yet.
            </span>
          </label>
        </TaskForm>
      )}
      <Prepared onSaved={onSaved} />
    </div>
  );
}

type Chosen = { name: string; text: string };

/** For a file that already has its own written manifest, including Upstox daily responses. */
function Prepared({ onSaved }: { onSaved: (id: string) => Promise<void> }) {
  const [manifest, setManifest] = useState("");
  const [csv, setCsv] = useState<Chosen | null>(null);
  const [response, setResponse] = useState<Chosen | null>(null);
  const [checked, setChecked] = useState<{
    csv: string;
    limitations: string[];
  } | null>(null);
  const [error, setError] = useState("");
  const choose = (then: (chosen: Chosen) => void) => (file: File) => {
    setError("");
    setChecked(null);
    void contents(file)
      .then((text) => then({ name: file.name, text }))
      .catch((cause: Error) => setError(cause.message));
  };
  const parsed = () => {
    try {
      return JSON.parse(manifest) as Record<string, unknown>;
    } catch {
      throw new Error("The manifest isn’t valid JSON yet.");
    }
  };
  return (
    <details className="more">
      <summary>I have a manifest or an Upstox response</summary>
      <div className="stack">
        <Field
          label="Manifest (JSON)"
          hint="Needs id, revision, source_url, license, calendar, adjustment, captured_at, currency, sessions, synthetic and actions_complete. An Upstox response also needs instrument_key."
        >
          {(props) => (
            <textarea
              {...props}
              className="code"
              rows={6}
              spellCheck={false}
              value={manifest}
              onChange={(event) => {
                setManifest(event.target.value);
                setChecked(null);
              }}
            />
          )}
        </Field>
        <FilePick
          label="Choose the matching price file"
          hint="CSV, up to 2 MB"
          accept=".csv,text/csv"
          chosen={csv?.name}
          onPick={choose(setCsv)}
        />
        <FilePick
          label="Or choose an Upstox daily response"
          hint="JSON you saved yourself. Kosh doesn’t sign in to a broker."
          accept=".json,application/json"
          chosen={response?.name}
          onPick={choose(setResponse)}
        />
        {error && <Notice error>{error}</Notice>}
        {checked && (
          <Notice>
            The response covers every day in the manifest. Nothing is saved yet.{" "}
            {checked.limitations.join(" ")}
          </Notice>
        )}
        {response !== null && !checked ? (
          <TaskForm
            submit="Check the response"
            pending="Checking…"
            secondary
            onSubmit={async () => {
              const contract = parsed();
              setChecked(
                await request("/datasets/upstox/preview", {
                  raw: response.text,
                  instrument_key: contract.instrument_key,
                  sessions: contract.sessions,
                  captured_at: contract.captured_at,
                  action_affected: contract.action_affected ?? false,
                }),
              );
            }}
          />
        ) : (
          <TaskForm
            submit="Save these prices"
            secondary
            onSubmit={async () => {
              const prices = checked?.csv ?? csv?.text;
              if (!prices) throw new Error("Choose a price file first.");
              const saved = await request<{ id: string }>("/datasets", {
                csv: prices,
                manifest: parsed(),
                provider_raw: checked ? response?.text : null,
              });
              await onSaved(saved.id);
            }}
          />
        )}
      </div>
    </details>
  );
}
