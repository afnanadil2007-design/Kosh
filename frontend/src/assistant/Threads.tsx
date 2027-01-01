import { useMemo, useState } from "react";
import { MoreHorizontal } from "lucide-react";
import { useStore } from "../app/store";
import { Field, Modal, TaskForm } from "../shared/controls";
import type { Session } from "./session";

const heading = new Intl.DateTimeFormat("en-IN", {
  dateStyle: "long",
  timeZone: "Asia/Kolkata",
});

export function Threads({
  session,
  onOpen,
}: {
  session: Session;
  onOpen?: () => void;
}) {
  const { turns, titles, thread, older, live } = useStore(session);
  const [search, setSearch] = useState("");
  const [editing, setEditing] = useState<{
    kind: "rename" | "delete";
    id: string;
    title: string;
  } | null>(null);

  const days = useMemo(() => {
    const threads = new Map<string, { title: string; at: string }>();
    for (const turn of turns)
      threads.set(turn.conversation_id, {
        title:
          titles[turn.conversation_id] ??
          threads.get(turn.conversation_id)?.title ??
          turn.question,
        at: turn.created_at,
      });
    const wanted = search.trim().toLocaleLowerCase();
    const groups = new Map<string, [string, string][]>();
    for (const [id, item] of [...threads].reverse()) {
      if (wanted && !item.title.toLocaleLowerCase().includes(wanted)) continue;
      const name = heading.format(new Date(item.at));
      groups.set(name, [...(groups.get(name) ?? []), [id, item.title]]);
    }
    return [...groups];
  }, [search, titles, turns]);

  return (
    <nav className="threads" aria-label="Conversations" data-focus="ai.threads">
      {(turns.length > 0 || older !== "none") && (
        <input
          type="search"
          aria-label="Search conversations"
          placeholder="Search conversations"
          value={search}
          onChange={(event) => setSearch(event.target.value)}
        />
      )}
      {days.map(([name, items]) => (
        <section key={name}>
          <h2>{name}</h2>
          <ul>
            {items.map(([id, title]) => (
              <li key={id}>
                <button
                  type="button"
                  aria-current={id === thread || undefined}
                  title={title}
                  onClick={() => {
                    session.openThread(id);
                    onOpen?.();
                  }}
                >
                  {title}
                </button>
                <details
                  className="menu"
                  onBlur={(event) => {
                    if (
                      event.relatedTarget instanceof Node &&
                      !event.currentTarget.contains(event.relatedTarget)
                    )
                      event.currentTarget.open = false;
                  }}
                >
                  <summary
                    className="icon-button"
                    aria-label={`Options for ${title}`}
                  >
                    <MoreHorizontal size={16} aria-hidden="true" />
                  </summary>
                  <div className="popover">
                    <button
                      type="button"
                      onClick={() =>
                        setEditing({
                          kind: "rename",
                          id,
                          title: title.slice(0, 100),
                        })
                      }
                    >
                      Rename
                    </button>
                    <button
                      type="button"
                      className="danger"
                      disabled={live?.thread === id}
                      onClick={() => setEditing({ kind: "delete", id, title })}
                    >
                      Delete
                    </button>
                  </div>
                </details>
              </li>
            ))}
          </ul>
        </section>
      ))}
      {!days.length && (
        <p className="quiet small">
          {search
            ? "No conversation matches."
            : "Your conversations appear here."}
        </p>
      )}
      {older !== "none" && (
        <button
          type="button"
          className="text-button"
          disabled={older === "loading"}
          onClick={() => void session.loadOlder()}
        >
          {older === "loading" ? "Loading…" : "Load older conversations"}
        </button>
      )}
      {editing?.kind === "rename" && (
        <Modal title="Rename conversation" onClose={() => setEditing(null)}>
          <TaskForm
            submit="Save name"
            onSubmit={async () => {
              await session.rename(editing.id, editing.title.trim());
              setEditing(null);
            }}
          >
            <Field label="Conversation name">
              {(props) => (
                <input
                  {...props}
                  required
                  maxLength={100}
                  value={editing.title}
                  onChange={(event) =>
                    setEditing({ ...editing, title: event.target.value })
                  }
                />
              )}
            </Field>
          </TaskForm>
        </Modal>
      )}
      {editing?.kind === "delete" && (
        <Modal
          title="Delete this conversation?"
          onClose={() => setEditing(null)}
        >
          <TaskForm
            submit="Delete conversation"
            pending="Deleting…"
            onSubmit={async () => {
              await session.remove(editing.id);
              setEditing(null);
            }}
          >
            <p>“{editing.title}” and its answers are removed from this book.</p>
          </TaskForm>
        </Modal>
      )}
    </nav>
  );
}
