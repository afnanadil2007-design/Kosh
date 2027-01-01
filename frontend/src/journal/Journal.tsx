import { useEffect, useRef, useState } from "react";
import { ArrowLeft } from "lucide-react";
import { useStore } from "../app/store";
import { centre, workspace } from "../app/workspace";
import type { State } from "../shared/types";
import { download } from "../ui/download";
import { Composer } from "./Composer";
import { dropOrphans } from "./draft";
import { Entries } from "./Entries";
import { EVERYTHING } from "./finding";
import { back, close, NEW, swap, usePlace, visit } from "./place";
import { Reading } from "./Reading";
import "./journal.css";

/** Tells other windows on this book that its entries changed. Nothing written is ever sent. */
function useOtherWindows(book: string, reload: () => Promise<State>) {
  const channel = useRef<BroadcastChannel | null>(null);
  useEffect(() => {
    // An entry deleted elsewhere should leave this window too, not wait for a visit.
    const refresh = () => void reload().catch(() => undefined);
    const other =
      "BroadcastChannel" in window
        ? new BroadcastChannel(`kosh:journal:${book}`)
        : null;
    channel.current = other;
    other?.addEventListener("message", refresh);
    window.addEventListener("focus", refresh);
    return () => {
      other?.close();
      window.removeEventListener("focus", refresh);
    };
  }, [book, reload]);
  return () => channel.current?.postMessage("changed");
}

/** Follows what opens and closes, so the keyboard is where the eye is. */
function useFocus(open: string, editing: boolean) {
  const root = useRef<HTMLDivElement>(null);
  const place = editing ? `${open}/edit` : open;
  const before = useRef(place);
  useEffect(() => {
    const last = before.current;
    if (last === place) return;
    before.current = place;
    const find = (what: string) =>
      Array.from(root.current?.querySelectorAll<HTMLElement>(what) ?? []).find(
        (element) => element.getClientRects().length,
      );
    const target =
      open === NEW || editing
        ? find(".entry-form textarea")
        : open
          ? find(".reading h2")
          : (find(`[data-row="${last.split("/")[0]}"]`) ??
            find(".new-entry") ??
            find(".entry-form textarea"));
    if (!target) return;
    target.focus({ preventScroll: true });
    centre(target);
  }, [open, editing, place]);
  return root;
}

export default function Journal({
  state,
  reload,
  onOpenTest,
}: {
  state: State;
  reload: () => Promise<State>;
  onOpenTest: (run: string) => void;
}) {
  const { handoff } = useStore(workspace);
  const [test, setTest] = useState(() => handoff?.run ?? "");
  const [filter, setFilter] = useState(EVERYTHING);
  const [status, setStatus] = useState("");
  const { open, editing } = usePlace();
  const root = useFocus(open, editing);
  const book = state.setup.book_id;
  const tellOthers = useOtherWindows(book, reload);
  const entry = state.journal.find((item) => item.id === open);

  useEffect(() => {
    if (!handoff) return;
    setTest(handoff.run);
    workspace.set({ handoff: null });
    visit(NEW);
  }, [handoff]);
  useEffect(() => dropOrphans(book, state.journal), [book, state.journal]);

  return (
    <div className="journal-page" ref={root}>
      <p className="muted">
        Write down what you decide, and why. It stays on this computer, and Ask
        Kosh can’t read it.
      </p>
      <p className="sr-only" role="status">
        {status}
      </p>
      <div
        className="journal"
        data-open={!!entry || open === NEW}
        data-writing={!entry || editing}
        data-empty={!state.journal.length}
      >
        <div className="journal-pane">
          <button
            type="button"
            className="text-button to-entries"
            onClick={() => (editing && entry ? back(entry.id) : close())}
          >
            <ArrowLeft size={16} aria-hidden="true" />
            {editing ? "Back to the entry" : "All entries"}
          </button>
          {open && open !== NEW && !entry && (
            <p className="notice">That entry is no longer in this book.</p>
          )}
          {entry && !editing ? (
            <Reading
              key={entry.id}
              state={state}
              entry={entry}
              onOpenTest={onOpenTest}
              onDeleted={async () => {
                tellOthers();
                close();
                await reload();
                setStatus("Entry deleted.");
              }}
            />
          ) : (
            <Composer
              key={entry?.id ?? NEW}
              state={state}
              entry={entry}
              test={test}
              reload={reload}
              onSaved={(id) => {
                tellOthers();
                setTest("");
                setFilter(EVERYTHING);
                void reload().then(() => {
                  setStatus(entry ? "Changes saved." : "Entry saved.");
                  if (entry) back(id);
                  else if (open === NEW) swap(id);
                  else visit(id);
                });
              }}
            />
          )}
        </div>
        <div className="stack journal-past">
          <Entries
            state={state}
            open={open}
            filter={filter}
            onFilter={setFilter}
          />
          {state.journal.length > 0 && (
            <button
              type="button"
              className="text-button"
              onClick={() =>
                download("kosh-private-journal.json", state.journal)
              }
            >
              Download every entry
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
