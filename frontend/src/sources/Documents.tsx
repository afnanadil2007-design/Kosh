import { useCallback, useEffect, useRef, useState } from "react";
import { Search } from "lucide-react";
import { api, request, type SourceDocument } from "./library";
import { today } from "../ui/format";
import { Field, Modal, Notice, TaskForm } from "../shared/controls";
import type { components } from "../schema";
import { day } from "../ui/format";
import { AddDocument } from "./AddDocument";
import { count } from "./observations";

type SearchResult = components["schemas"]["SearchResult"];

/** One line about where a document stands today, from the server's own checks. */
function standing({ published, edition, status }: SourceDocument) {
  const parts = [published ? `Published ${day(published)}` : "No date given"];
  if (edition !== "1") parts.push(`edition ${edition}`);
  if (status === "stale") parts.push("more than a year old");
  if (status === "superseded") parts.push("replaced by a newer edition");
  return parts.join(", ");
}

/** Why some documents were not searched. Each reason comes from the server's own checks. */
const LEFT_OUT: Record<string, string> = {
  excluded_undated: "without a publication date",
  hindsight: "published later than today",
  superseded: "replaced by a newer edition",
  dated_outside_requested_scope: "with a publication date",
};

function Detail({
  document,
  onClose,
  onRemoved,
}: {
  document: SourceDocument;
  onClose: () => void;
  onRemoved: () => Promise<void>;
}) {
  const [removing, setRemoving] = useState(false);
  return (
    <Modal title={document.title} onClose={onClose}>
      <div className="stack">
        <dl className="facts">
          <div>
            <dt>From</dt>
            <dd>{document.publisher}</dd>
          </div>
          <div>
            <dt>Date</dt>
            <dd>
              {document.published ? day(document.published) : "Not given"}
            </dd>
          </div>
          <div>
            <dt>Edition</dt>
            <dd>{document.edition}</dd>
          </div>
          <div>
            <dt>Searchable parts</dt>
            <dd>{document.passage_count}</dd>
          </div>
        </dl>
        {document.warnings.filter(Boolean).map((warning) => (
          <p key={warning} className="muted small">
            {warning}
          </p>
        ))}
        <Field label="The text Kosh searches">
          {(props) => (
            <textarea {...props} readOnly rows={12} value={document.content} />
          )}
        </Field>
        {removing ? (
          <div className="notice">
            <TaskForm
              submit="Remove it"
              pending="Removing…"
              beside={
                <button
                  type="button"
                  className="secondary"
                  onClick={() => setRemoving(false)}
                >
                  Keep it
                </button>
              }
              onSubmit={async () => {
                await api.removeDocument(document.id);
                await onRemoved();
              }}
            >
              <p>
                Searches and answers will stop using it. Quotes already in past
                answers and journal entries stay, and so do backups you made
                earlier.
              </p>
            </TaskForm>
          </div>
        ) : (
          <button
            type="button"
            className="text-button danger"
            onClick={() => setRemoving(true)}
          >
            Remove this document
          </button>
        )}
      </div>
    </Modal>
  );
}

function Finder({ documents }: { documents: SourceDocument[] }) {
  const [query, setQuery] = useState("");
  const [within, setWithin] = useState("");
  const [undated, setUndated] = useState(false);
  const [results, setResults] = useState<SearchResult | null>(null);
  const latest = useRef(0);
  const search = async (includeUndated: boolean) => {
    const mine = ++latest.current;
    const found = await request<SearchResult>("/library/search", {
      query: query.trim(),
      as_of: today(),
      document_id: within || null,
      include_undated: includeUndated,
    });
    if (mine === latest.current) setResults(found);
  };
  const forget = () => {
    latest.current += 1;
    setResults(null);
  };
  return (
    <div className="stack">
      <TaskForm
        submit="Search"
        pending="Searching…"
        onSubmit={() => search(undated)}
      >
        <div className="finder">
          <Field label="Words to find">
            {(props) => (
              <div className="search-input">
                <Search size={16} aria-hidden="true" />
                <input
                  {...props}
                  type="search"
                  required
                  minLength={2}
                  maxLength={600}
                  value={query}
                  onChange={(event) => {
                    forget();
                    setQuery(event.target.value);
                  }}
                />
              </div>
            )}
          </Field>
          {documents.length > 1 && (
            <Field label="Look in">
              {(props) => (
                <select
                  {...props}
                  value={within}
                  onChange={(event) => {
                    forget();
                    setWithin(event.target.value);
                  }}
                >
                  <option value="">Every document</option>
                  {documents.map((document) => (
                    <option key={document.id} value={document.id}>
                      {document.title}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          )}
        </div>
        <label className="tick">
          <input
            type="checkbox"
            checked={undated}
            onChange={(event) => {
              forget();
              setUndated(event.target.checked);
            }}
          />
          <span>Include documents without a publication date</span>
        </label>
      </TaskForm>
      {results && (
        <div className="stack-s">
          <p role="status">
            {results.citations.length
              ? `${count(results.citations.length, "matching passage")}. A match shares your words; it doesn’t prove a claim.`
              : "Nothing matched. Try another word."}
          </p>
          {Object.entries(results.excluded).map(([why, number]) => (
            <p key={why} className="muted small">
              Left out: {count(number as number, "document")}{" "}
              {LEFT_OUT[why] ?? why.replaceAll("_", " ")}.
            </p>
          ))}
          {results.conflicts.map((conflict) => (
            <Notice key={conflict}>{conflict}</Notice>
          ))}
          <ul className="rows">
            {results.citations.map((citation) => (
              <li key={citation.passage_id} className="passage">
                <blockquote>{citation.text}</blockquote>
                <p className="muted small">
                  {citation.title}, {citation.locator}.{" "}
                  {citation.published
                    ? `Published ${day(citation.published)}`
                    : "No date given"}
                </p>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

/** Files the person wants to search and quote. They never change a balance. */
export function Documents({ bookId }: { bookId: string }) {
  const [documents, setDocuments] = useState<SourceDocument[] | null>(null);
  const [open, setOpen] = useState<SourceDocument | null>(null);
  const [error, setError] = useState("");
  const [rebuilt, setRebuilt] = useState("");
  const load = useCallback(async () => {
    setDocuments((await api.library()).documents);
    setError("");
  }, []);
  useEffect(() => {
    load().catch((cause: Error) => setError(cause.message));
  }, [load]);
  if (!documents)
    return error ? (
      <Notice error>{error}</Notice>
    ) : (
      <span className="skeleton" style={{ height: 180 }} />
    );
  const has = documents.length > 0;
  return (
    <div
      className={has ? "split" : "first-document"}
      data-focus="sources.documents"
    >
      {has && (
        <div className="stack">
          <section className="panel stack" aria-labelledby="documents">
            <h2 id="documents">Your documents</h2>
            {error && <Notice error>{error}</Notice>}
            <ul className="rows documents">
              {documents.map((document) => (
                <li key={document.id}>
                  <button
                    type="button"
                    className="row-button"
                    onClick={() => setOpen(document)}
                  >
                    {document.title}
                  </button>
                  <p className="muted small">{standing(document)}</p>
                </li>
              ))}
            </ul>
          </section>
          <section className="panel stack" aria-labelledby="finder">
            <h2 id="finder">Find a passage</h2>
            <Finder documents={documents} />
            <details className="more">
              <summary>Search isn’t finding something it should</summary>
              <TaskForm
                secondary
                submit="Rebuild the search index"
                pending="Rebuilding…"
                onSubmit={async () => {
                  const { passage_count } = await request<{
                    passage_count: number;
                  }>("/library/reindex", {});
                  setRebuilt(
                    `Rebuilt from ${count(passage_count, "passage")}.`,
                  );
                }}
              >
                <p className="muted small">
                  This reads your saved documents again. It changes none of
                  them.
                </p>
              </TaskForm>
              {rebuilt && <p role="status">{rebuilt}</p>}
            </details>
          </section>
        </div>
      )}
      <AddDocument bookId={bookId} documents={documents} onAdded={load} />
      {open && (
        <Detail
          document={open}
          onClose={() => setOpen(null)}
          onRemoved={async () => {
            setOpen(null);
            await load();
          }}
        />
      )}
    </div>
  );
}
