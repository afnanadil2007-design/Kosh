import { useEffect, useRef, useState, type CSSProperties } from "react";
import {
  ArrowDown,
  History,
  Maximize2,
  PanelRight,
  SquarePen,
  X,
} from "lucide-react";
import { useStore } from "../app/store";
import { DOCK, dockWidth, sheet, workspace } from "../app/workspace";
import { Composer } from "./Composer";
import type { Session } from "./session";
import { Start } from "./Start";
import { Threads } from "./Threads";
import { LiveTurn, Turn } from "./Turn";
import { useFollow } from "./useFollow";

function Resizer({ onWidth }: { onWidth: (width: number) => void }) {
  const [width, setWidth] = useState(dockWidth.read);
  const apply = (value: number) => {
    const next = Math.round(Math.min(DOCK.max, Math.max(DOCK.min, value)));
    setWidth(next);
    onWidth(next);
    dockWidth.write(next);
  };
  return (
    <div
      className="resizer"
      role="separator"
      aria-orientation="vertical"
      aria-label="Assistant width"
      aria-valuemin={DOCK.min}
      aria-valuemax={DOCK.max}
      aria-valuenow={width}
      tabIndex={0}
      onKeyDown={(event) => {
        const step = { ArrowLeft: 16, ArrowRight: -16 }[event.key];
        if (!step) return;
        event.preventDefault();
        apply(width + step);
      }}
      onDoubleClick={() => apply(DOCK.initial)}
      onPointerDown={(event) => {
        event.preventDefault();
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={(event) => {
        if (event.currentTarget.hasPointerCapture(event.pointerId))
          apply(window.innerWidth - event.clientX);
      }}
    />
  );
}

/**
 * One panel in two shapes. The dock and the full view are the same element with the same
 * transcript and composer, so switching keeps the draft, the scroll position and a running answer.
 */
export function Assistant({
  session,
  open,
  full,
}: {
  session: Session;
  open: boolean;
  full: boolean;
}) {
  const {
    turns,
    live,
    thread,
    titles,
    notice,
    history: loaded,
    older,
  } = useStore(session);
  const { listed } = useStore(workspace);
  const [listing, setListing] = useState(false);
  const input = useRef<HTMLTextAreaElement>(null);
  const history = useRef<HTMLButtonElement>(null);
  const messages = turns.filter((turn) => turn.conversation_id === thread);
  const current = live?.thread === thread ? live : null;
  const { view, body, away, follow } = useFollow(
    thread,
    !messages.length && !current,
  );
  const last = messages.at(-1);
  const title =
    titles[thread] ?? messages[0]?.question ?? current?.question ?? "Kosh";

  useEffect(() => {
    if (!open) return;
    void session.start();
    // A phone keyboard would cover the suggestions, so only a keyboard user is taken there.
    if (!sheet() && matchMedia("(pointer: fine)").matches)
      input.current?.focus({ preventScroll: true });
  }, [open, session]);
  useEffect(() => {
    if (listed) setListing(true);
  }, [listed]);
  // A question always brings its own answer into view, wherever it was sent from.
  const asked = current?.id;
  useEffect(() => {
    if (asked) follow();
  }, [asked, follow]);

  // The button that opens the chat only comes back once the page behind it is on screen.
  const closing = useRef(false);
  useEffect(() => {
    if (open || !closing.current) return;
    closing.current = false;
    document.getElementById("ask-kosh")?.focus();
  }, [open]);

  const [width, setWidth] = useState(dockWidth.read);
  // Full, it is the page: the one main region, with the one top heading.
  const Title = full ? "h1" : "h2";
  return (
    <div
      id="assistant"
      className="assistant"
      role={full ? "main" : "complementary"}
      aria-label={full ? "Kosh AI" : "Ask Kosh"}
      data-mode={full ? "full" : "dock"}
      data-route={full ? "ai" : undefined}
      data-first={loaded === "ready" && !turns.length && older === "none"}
      hidden={!open}
      style={{ "--dock": `${width}px` } as CSSProperties}
    >
      {!full && <Resizer onWidth={setWidth} />}
      <div className="chat-head">
        <Title title={title}>{title}</Title>
        <button
          type="button"
          className="icon-button"
          aria-label="New chat"
          title="New chat"
          onClick={() => {
            session.newThread();
            setListing(false);
            input.current?.focus();
          }}
        >
          <SquarePen size={17} aria-hidden="true" />
        </button>
        <button
          type="button"
          className="icon-button chat-history"
          ref={history}
          aria-label={listing ? "Hide conversations" : "Show conversations"}
          title="Conversations"
          aria-expanded={listing}
          onClick={() => setListing(!listing)}
        >
          <History size={17} aria-hidden="true" />
        </button>
        <button
          type="button"
          className="icon-button chat-expand"
          aria-label={full ? "Dock beside the page" : "Open full view"}
          title={full ? "Dock beside the page" : "Open full view"}
          onClick={() => (full ? workspace.dock() : workspace.go("ai"))}
        >
          {full ? (
            <PanelRight size={17} aria-hidden="true" />
          ) : (
            <Maximize2 size={16} aria-hidden="true" />
          )}
        </button>
        <button
          type="button"
          className="icon-button"
          aria-label="Close Ask Kosh"
          title="Close"
          onClick={() => {
            closing.current = true;
            workspace.close();
          }}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <div
        className="chat-list"
        data-open={listing}
        onKeyDown={(event) => {
          if (event.key !== "Escape" || !listing || event.defaultPrevented)
            return;
          setListing(false);
          history.current?.focus();
        }}
      >
        <Threads session={session} onOpen={() => setListing(false)} />
      </div>
      <div className="chat-main" inert={listing && !full}>
        <div
          className="transcript"
          ref={view}
          role="log"
          aria-label="Conversation"
          aria-live="off"
          tabIndex={0}
        >
          <div className="transcript-body" ref={body}>
            {messages.map((turn) => (
              <Turn
                key={turn.id}
                turn={turn}
                latest={turn === last && !current}
                session={session}
              />
            ))}
            {current && <LiveTurn live={current} session={session} />}
            {!messages.length && !current && (
              <Start session={session} full={full} />
            )}
          </div>
        </div>
        {away && (
          <button type="button" className="jump" onClick={follow}>
            <ArrowDown size={15} aria-hidden="true" /> Jump to latest
          </button>
        )}
        <Composer session={session} input={input} onSend={follow} />
      </div>
      {/* One announcement per answer. Reading out every update would be noise. */}
      <p className="sr-only" role="status">
        {current
          ? current.label
          : notice || last?.blocks[0]?.text.slice(0, 220)}
      </p>
    </div>
  );
}
