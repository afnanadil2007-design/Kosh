import { useEffect, useState } from "react";
import { api, request, type SourceDocument } from "./library";
import { today } from "../ui/format";
import { requestId } from "../shared/api";
import { Field, Notice, TaskForm } from "../shared/controls";
import type { components } from "../schema";
import { FilePick } from "../ui/FilePick";

type Task = components["schemas"]["ExtractionTask"];

const LIMIT = 20 * 1024 * 1024;
const EMPTY = { title: "", published: "", from: "", replaces: "", edition: "" };
const reading = (task: Task) =>
  ["queued", "validating", "extracting", "indexing"].includes(task.state);

/** “2” after “1”. An edition named any other way needs a name from the person. */
const following = (edition: string) =>
  /^\d{1,4}$/.test(edition) ? String(Number(edition) + 1) : "";

async function base64(file: File) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let at = 0; at < bytes.length; at += 8192)
    binary += String.fromCharCode(...bytes.subarray(at, at + 8192));
  return btoa(binary);
}

/**
 * Kosh reads the text out of a file on this computer, shows it, and only adds it once the person
 * confirms. The reading carries on if they leave, so its ID is kept for this browser tab.
 */
export function AddDocument({
  bookId,
  documents,
  onAdded,
}: {
  bookId: string;
  documents: SourceDocument[];
  onAdded: () => Promise<void>;
}) {
  const key = `kosh-document-extraction:${bookId}`;
  const [id, setId] = useState(() => sessionStorage.getItem(key));
  const [task, setTask] = useState<Task | null>(null);
  const [error, setError] = useState("");
  const [added, setAdded] = useState("");
  const [form, setForm] = useState(EMPTY);
  const older = documents.find((document) => document.id === form.replaces);
  const field = (name: keyof typeof form) => ({
    value: form[name],
    onChange: (event: { target: { value: string } }) =>
      setForm({ ...form, [name]: event.target.value }),
  });

  useEffect(() => {
    if (!id) return;
    const stop = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const next = await request<Task>(
          `/library/extractions/${encodeURIComponent(id)}`,
          undefined,
          stop.signal,
        );
        setTask(next);
        if (reading(next)) timer = setTimeout(() => void poll(), 400);
      } catch (cause) {
        if (!stop.signal.aborted) setError((cause as Error).message);
      }
    };
    void poll();
    return () => {
      stop.abort();
      clearTimeout(timer);
    };
  }, [id]);

  const clear = () => {
    sessionStorage.removeItem(key);
    setId(null);
    setTask(null);
  };
  const upload = async (file: File) => {
    setError("");
    setAdded("");
    if (file.size > LIMIT) throw new Error("Choose a file under 20 MB.");
    const started = await request<Task>("/library/extractions", {
      request_id: requestId(),
      filename: file.name,
      data_base64: await base64(file),
    });
    setForm({
      ...EMPTY,
      title: file.name.replace(/\.[^.]+$/, "").slice(0, 160),
    });
    sessionStorage.setItem(key, started.id);
    setTask(started);
    setId(started.id);
  };
  const discard = async () => {
    if (!task) return;
    if (task.state !== "failed")
      await request(
        `/library/extractions/${encodeURIComponent(task.id)}/cancel`,
        {},
      );
    clear();
  };

  return (
    <section className="panel stack" aria-labelledby="add-document">
      <h2 id="add-document">Add a document</h2>
      {!task && (
        <>
          {!documents.length && (
            <p className="muted">
              Add a factsheet, letter or article. Kosh can then find a passage
              in it and quote it with its page and date.
            </p>
          )}
          <FilePick
            label="Choose a document"
            hint="PDF, Word, HTML or text. Up to 20 MB and 200 pages."
            accept=".txt,.md,.pdf,.html,.htm,.docx"
            onPick={(file) =>
              void upload(file).catch((cause: Error) => setError(cause.message))
            }
          />
          <p className="muted small">
            It’s read on this computer and nothing is uploaded. A scanned page
            has no text to read. Add only what you’re allowed to keep.
          </p>
        </>
      )}
      <p role="status" className={added || task ? undefined : "sr-only"}>
        {task
          ? reading(task)
            ? `Reading ${task.filename}…`
            : task.state === "ready"
              ? "Check the text below. It isn’t searchable until you add it."
              : `Kosh couldn’t read ${task.filename}.`
          : added}
      </p>
      {task?.error && <Notice error>{task.error}</Notice>}
      {task?.warnings?.map((warning) => (
        <p key={warning} className="notice">
          {warning}
        </p>
      ))}
      {error && <Notice error>{error}</Notice>}
      {task?.state === "ready" ? (
        <TaskForm
          submit="Add to my documents"
          pending="Adding…"
          beside={
            <button
              type="button"
              className="secondary"
              onClick={() =>
                void discard().catch((cause: Error) => setError(cause.message))
              }
            >
              Discard
            </button>
          }
          onSubmit={async () => {
            const document = await api.importDocument({
              source_key:
                older?.source_key ??
                `reference-${task.original_hash.slice(0, 20)}`,
              edition: older ? form.edition.trim() : "1",
              supersedes_id: older?.id ?? null,
              filename: task.filename,
              title: form.title || task.filename,
              publisher: "User-supplied reference",
              identifier: form.from || `local:${task.filename}`,
              published: form.published || null,
              effective: null,
              accessed: today(),
              rights: "user-supplied",
              rights_note:
                "Imported locally by the user; not approved for redistribution.",
              claim_key: "",
              claim_span: "",
              content: task.content ?? "",
              extraction_id: task.id,
            });
            clear();
            setAdded(`Added ${document.title}. You can search it now.`);
            await onAdded();
          }}
        >
          <Field
            label="Text from the file"
            hint="Tables can lose their layout, so compare any figures with the original."
          >
            {(props) => (
              <textarea
                {...props}
                rows={8}
                readOnly
                value={task.content ?? ""}
              />
            )}
          </Field>
          <Field label="Title">
            {(props) => (
              <input
                {...props}
                required
                minLength={3}
                maxLength={160}
                {...field("title")}
              />
            )}
          </Field>
          {documents.length > 0 && (
            <Field label="Does it replace an older document?">
              {(props) => (
                <select
                  {...props}
                  value={form.replaces}
                  onChange={(event) => {
                    const prior = documents.find(
                      (document) => document.id === event.target.value,
                    );
                    setForm({
                      ...form,
                      replaces: prior?.id ?? "",
                      edition: prior ? following(prior.edition) : "",
                    });
                  }}
                >
                  <option value="">No, it’s a new one</option>
                  {documents
                    .filter((document) => document.status !== "superseded")
                    .map((document) => (
                      <option key={document.id} value={document.id}>
                        {document.title}, edition {document.edition}
                      </option>
                    ))}
                </select>
              )}
            </Field>
          )}
          {older && (
            <Field
              label="Edition"
              hint="Searches will use this edition instead of the older one."
            >
              {(props) => (
                <input
                  {...props}
                  required
                  maxLength={40}
                  {...field("edition")}
                />
              )}
            </Field>
          )}
          <Field
            label={older ? "Publication date" : "Publication date (optional)"}
            hint={
              older
                ? "Kosh needs it to know which edition is newer."
                : "Leave it empty if you don’t know. Searches skip undated documents unless you include them."
            }
          >
            {(props) => (
              <input
                {...props}
                required={!!older}
                type="date"
                max={today()}
                {...field("published")}
              />
            )}
          </Field>
          <Field
            label="Where it came from (optional)"
            hint="A web address or an ID."
          >
            {(props) => <input {...props} maxLength={400} {...field("from")} />}
          </Field>
        </TaskForm>
      ) : (
        task && (
          <button
            type="button"
            className="secondary"
            onClick={() =>
              void discard().catch((cause: Error) => setError(cause.message))
            }
          >
            {reading(task) ? "Stop reading" : "Choose another file"}
          </button>
        )
      )}
    </section>
  );
}
