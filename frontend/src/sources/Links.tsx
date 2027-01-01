import { useState } from "react";
import { today } from "../ui/format";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import { Field, Modal, TaskForm } from "../shared/controls";
import { day } from "../ui/format";
import { nameOf } from "./observations";
import { COVERED, type ResearchState } from "./useResearch";

/** Keeps a link and what the person typed about it. The page itself is never opened. */
export function SaveLink({
  state,
  onSaved,
}: {
  state: State;
  onSaved: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const { holdings } = state.portfolio;
  const [form, setForm] = useState({
    title: "",
    url: "",
    publisher: "",
    published: "",
    instrument: holdings[0]?.instrument ?? "",
  });
  const field = (name: keyof typeof form) => ({
    required: true,
    value: form[name],
    onChange: (event: { target: { value: string } }) =>
      setForm({ ...form, [name]: event.target.value }),
  });
  if (!holdings.length) return null;
  return (
    <>
      <button type="button" className="secondary" onClick={() => setOpen(true)}>
        Save a link
      </button>
      {open && (
        <Modal title="Save a link" onClose={() => setOpen(false)}>
          <TaskForm
            submit="Save the link"
            onSubmit={async () => {
              await request("/research/links", {
                ...form,
                acknowledge_link_only: true,
              });
              setForm({ ...form, title: "", url: "" });
              setOpen(false);
              await onSaved();
            }}
          >
            <p className="muted">
              For guides on sec.gov and investor.gov. Kosh keeps the link and
              your description. It doesn’t open the page or check what it says.
            </p>
            <Field label="Web address">
              {(props) => (
                <input
                  {...props}
                  type="url"
                  maxLength={2048}
                  placeholder="https://www.investor.gov/…"
                  {...field("url")}
                />
              )}
            </Field>
            <Field label="Title">
              {(props) => (
                <input {...props} maxLength={250} {...field("title")} />
              )}
            </Field>
            <div className="pair wide">
              <Field label="Publisher">
                {(props) => (
                  <input {...props} maxLength={100} {...field("publisher")} />
                )}
              </Field>
              <Field label="Publication date">
                {(props) => (
                  <input
                    {...props}
                    type="date"
                    max={today()}
                    {...field("published")}
                  />
                )}
              </Field>
            </div>
            <Field label="Which holding is it about?">
              {(props) => (
                <select {...props} {...field("instrument")}>
                  {holdings.map((item) => {
                    const { name, code } = nameOf(state, item.instrument);
                    return (
                      <option key={item.instrument} value={item.instrument}>
                        {code ? `${name} (${code})` : name}
                      </option>
                    );
                  })}
                </select>
              )}
            </Field>
          </TaskForm>
        </Modal>
      )}
    </>
  );
}

/** Links from a public index. Their dates aren't confirmed, so they never count as news. */
export function Leads({
  tasks,
  onChecked,
}: {
  tasks: ResearchState["tasks"];
  onChecked: () => Promise<void>;
}) {
  const last = tasks.find((task) => task.mode === "gdelt-discovery");
  return (
    <details className="more">
      <summary>Look for other public links</summary>
      <div className="stack-s">
        <TaskForm
          secondary
          submit="Search for Infosys"
          pending="Searching…"
          onSubmit={async () => {
            await request("/research/refresh", {
              kind: "discovery",
              instrument: COVERED,
              use_cache: false,
            });
            await onChecked();
          }}
        >
          <p className="muted small">
            This sends the word “Infosys” to GDELT, a public news index. Your
            balances and documents stay here. The links it returns have no
            confirmed dates, so Kosh keeps them apart from news and never uses
            them in an answer.
          </p>
        </TaskForm>
        {last && (
          <>
            {last.errors.map((message) => (
              <p key={message} className="muted small">
                {message}
              </p>
            ))}
            {last.status === "completed" && !last.leads?.length && (
              <p className="muted small">
                No links came back. That doesn’t mean there is no news.
              </p>
            )}
            <ul className="rows articles">
              {last.leads?.map((lead) => (
                <li key={lead.url}>
                  {lead.url.startsWith("https://") ? (
                    <a
                      href={lead.url}
                      target="_blank"
                      rel="noreferrer noopener"
                    >
                      {lead.title}
                    </a>
                  ) : (
                    <strong>{lead.title}</strong>
                  )}
                  <p className="muted small">
                    {lead.publisher}, found {day(lead.discovered_at)}. Date not
                    confirmed: {lead.publication_basis}
                  </p>
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    </details>
  );
}
