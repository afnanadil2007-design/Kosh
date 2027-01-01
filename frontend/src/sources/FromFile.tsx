import { useState } from "react";
import { Download } from "lucide-react";
import { Field, Notice, TaskForm } from "../shared/controls";
import { FilePick } from "../ui/FilePick";

export type Loaded = { text: string; source: string; account: string };

const LIMIT = 500_000;
const COLUMNS = [
  ["effective_at", "The date, such as 2026-12-24."],
  [
    "kind",
    "holding, cash, buy, sell, deposit, withdrawal, quote, fee, distribution or sip.",
  ],
  ["instrument", "The ISIN with ISIN: in front, such as ISIN:INE009A01021."],
  ["quantity, price", "Units, and the price of one unit if you have it."],
  ["amount", "Rupees, for cash, trades and money moved."],
  ["original_id", "The record’s own number, if your statement has one."],
] as const;

/** Reads the file and finds the account name it uses, so nobody has to type it twice. */
async function read(file: File): Promise<Loaded> {
  if (file.size > LIMIT) throw new Error("Choose a file under 500 KB.");
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(
      await file.arrayBuffer(),
    );
  } catch {
    throw new Error("Save the file as a UTF-8 CSV and choose it again.");
  }
  const [head = "", first = ""] = text.replace(/^\uFEFF/, "").split(/\r?\n/);
  const at = head.split(",").indexOf("account_id");
  return {
    text,
    source: file.name.replace(/\.csv$/i, "").slice(0, 100) || "My statement",
    account: (at < 0 ? "" : (first.split(",")[at] ?? "").trim()) || "account-1",
  };
}

export function FromFile({
  onReady,
}: {
  onReady: (loaded: Loaded) => Promise<void>;
}) {
  const [name, setName] = useState<string | null>(null);
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [error, setError] = useState("");
  return (
    <div className="stack">
      <p className="muted">
        Kosh reads its own CSV layout. Broker PDFs and exports need copying into
        the template first.
      </p>
      <a
        className="secondary template"
        href="/api/companion/source-template"
        download="kosh-observation-v1.csv"
      >
        <Download size={16} aria-hidden="true" />
        Download the template
      </a>
      <details className="more">
        <summary>What goes in each column</summary>
        <dl className="column-guide">
          {COLUMNS.map(([column, meaning]) => (
            <div key={column}>
              <dt>
                <code>{column}</code>
              </dt>
              <dd>{meaning}</dd>
            </div>
          ))}
        </dl>
        <p className="muted small">
          Leave a cell empty when you don’t know the value.
        </p>
      </details>
      <FilePick
        label="Choose your CSV file"
        hint="Or drop it here. Up to 500 KB and 2,000 records."
        accept=".csv,text/csv"
        chosen={name}
        onPick={(file) => {
          setError("");
          setLoaded(null);
          setName(file.name);
          read(file)
            .then(setLoaded)
            .catch((cause: Error) => setError(cause.message));
        }}
      />
      {error && <Notice error>{error}</Notice>}
      {loaded && (
        <TaskForm
          submit="Check this file"
          pending="Reading…"
          onSubmit={() => onReady(loaded)}
        >
          <div className="pair wide">
            <Field label="Name for this file">
              {(props) => (
                <input
                  {...props}
                  required
                  maxLength={100}
                  value={loaded.source}
                  onChange={(event) =>
                    setLoaded({ ...loaded, source: event.target.value })
                  }
                />
              )}
            </Field>
            <Field
              label="Account nickname"
              hint="Not your account number. Use the same nickname only for the same account."
            >
              {(props) => (
                <input
                  {...props}
                  required
                  maxLength={100}
                  value={loaded.account}
                  onChange={(event) =>
                    setLoaded({ ...loaded, account: event.target.value })
                  }
                />
              )}
            </Field>
          </div>
        </TaskForm>
      )}
    </div>
  );
}
