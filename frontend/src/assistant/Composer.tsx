import { useLayoutEffect, useRef, type RefObject } from "react";
import { ArrowUp, Square, X } from "lucide-react";
import { ROUTES } from "../app/routes";
import { toneOf } from "../app/connections";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import { naming, time } from "../ui/format";
import { useCardTools } from "./tools";
import { useCountdown } from "./useCountdown";
import type { Session } from "./session";

function ModeMenu({ session }: { session: Session }) {
  const { status, mode, sharing } = useStore(session);
  useStore(workspace); // The answer depends on what is selected.
  const now = session.hosted();
  const wait = useCountdown(status?.next_question_at);
  const label = now.state === "on" && wait ? `AI in ${wait} s` : now.label;
  const tone =
    now.state === "on"
      ? "good"
      : now.state === "ask"
        ? "care"
        : now.connection
          ? toneOf(now.connection.state)
          : "quiet";
  const menu = useRef<HTMLDetailsElement>(null);
  const expires = status?.available && status.session_expires_at;
  const budget = status?.budget;
  return (
    <details
      className="mode-menu"
      ref={menu}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !menu.current?.open) return;
        event.stopPropagation();
        menu.current.open = false;
        menu.current.querySelector("summary")?.focus();
      }}
      onBlur={(event) => {
        if (
          event.relatedTarget instanceof Node &&
          !event.currentTarget.contains(event.relatedTarget)
        )
          event.currentTarget.open = false;
      }}
    >
      <summary aria-label={`How questions are answered: ${now.label}`}>
        <span className="status-dot" data-tone={tone} aria-hidden="true" />
        {label}
      </summary>
      <div className="popover">
        <p>{now.reason}</p>
        {now.state === "on" && wait > 0 && (
          <p className="card-note">
            The free plan takes about one open question a minute. Everything
            Kosh can answer here still works at once.
          </p>
        )}
        <div
          className="segmented"
          role="group"
          aria-label="Preferred answer mode"
        >
          <button
            type="button"
            aria-pressed={mode === "auto"}
            onClick={() => session.setMode("auto")}
          >
            Auto
          </button>
          <button
            type="button"
            aria-pressed={mode === "local"}
            onClick={() => session.setMode("local")}
          >
            Local only
          </button>
        </div>
        {now.state !== "on" && (
          <p className="card-note">
            Lookups, what-ifs, examples and moving between pages work on this
            computer without it.
          </p>
        )}
        {status?.available &&
          !status.provider.startsWith("Groq") &&
          mode === "auto" && (
            <label className="check">
              <input
                type="checkbox"
                checked={sharing}
                onChange={(event) => session.setSharing(event.target.checked)}
              />
              <span>Share open questions with {status.model} this visit</span>
            </label>
          )}
        {expires ? (
          <p className="card-note">
            {status.model} is approved until {time(expires * 1000)}.
            {budget &&
              ` ${budget.remaining_calls} calls and ${Number(budget.remaining_tokens).toLocaleString("en-IN")} tokens are left today.`}
          </p>
        ) : null}
        <button
          type="button"
          className="text-button"
          onClick={() => {
            if (menu.current) menu.current.open = false;
            workspace.show("profile.ai");
          }}
        >
          AI connection settings
        </button>
      </div>
    </details>
  );
}

/** What the next question is about, when something is selected. */
function Context() {
  const { state } = useCardTools();
  const { attachment, instrument } = useStore(workspace);
  const holding = state.portfolio.holdings.find(
    (item) => item.instrument === instrument,
  );
  const selected =
    attachment?.label ??
    (instrument === "Cash"
      ? "Cash"
      : holding && naming(holding.instrument, holding.name).name);
  if (!selected) return null;
  return (
    <p className="context">
      <span className="context-chip">
        <span>{selected}</span>
        <button
          type="button"
          aria-label={`Stop looking at ${selected}`}
          onClick={() =>
            workspace.set(
              attachment ? { attachment: null } : { instrument: null },
            )
          }
        >
          <X size={13} aria-hidden="true" />
        </button>
      </span>
    </p>
  );
}

export function Composer({
  session,
  input,
  onSend,
}: {
  session: Session;
  input: RefObject<HTMLTextAreaElement | null>;
  onSend: () => void;
}) {
  const { draft, live, history, error, retry } = useStore(session);
  const { page } = useStore(workspace);
  const loading = history === "idle" || history === "loading";
  const can = !live && !loading && draft.trim().length > 1;

  useLayoutEffect(() => {
    const box = input.current;
    if (!box || CSS.supports("field-sizing", "content")) return;
    box.style.height = "0px";
    box.style.height = `${box.scrollHeight}px`;
  }, [draft, input]);

  function submit() {
    if (!can) return;
    onSend();
    void session.send(draft);
  }
  return (
    <form
      className="composer"
      onSubmit={(event) => {
        event.preventDefault();
        submit();
      }}
    >
      {error && (
        <div className="notice error" role="alert">
          <span>{error}</span>
          {history === "failed" ? (
            <button
              type="button"
              className="text-button"
              onClick={() => void session.start()}
            >
              Load chats again
            </button>
          ) : (
            retry && (
              <button
                type="button"
                className="text-button"
                onClick={session.retry}
              >
                Retry question
              </button>
            )
          )}
        </div>
      )}
      <div className="composer-box">
        <Context />
        <label className="sr-only" htmlFor="question">
          Your question
        </label>
        <textarea
          id="question"
          ref={input}
          rows={1}
          maxLength={1200}
          value={draft}
          placeholder="Ask, or say where to go"
          onChange={(event) => session.setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (
              event.key !== "Enter" ||
              event.shiftKey ||
              // Enter also confirms a word in an input method, which must not send it.
              event.nativeEvent.isComposing ||
              event.keyCode === 229
            )
              return;
            event.preventDefault();
            submit();
          }}
        />
        <div className="composer-row">
          <ModeMenu session={session} />
          <span className="context-page">On {ROUTES[page].title}</span>
          {live ? (
            <button
              type="button"
              className="send"
              aria-label="Stop request"
              disabled={live.phase === "stopping"}
              onClick={() => void session.stop()}
            >
              <Square size={14} fill="currentColor" aria-hidden="true" />
            </button>
          ) : (
            <button
              type="submit"
              className="send"
              aria-label="Send question"
              // Stays focusable, so a keyboard user can find out why nothing is sent.
              aria-disabled={!can}
            >
              <ArrowUp size={18} aria-hidden="true" />
            </button>
          )}
        </div>
      </div>
    </form>
  );
}
