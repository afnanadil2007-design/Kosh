import { useState } from "react";
import { ArrowRight } from "lucide-react";
import { Mark } from "../app/Mark";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import { Notice } from "../shared/controls";
import { Segmented } from "../ui/Segmented";
import { Strip } from "../ui/Strip";

/** The same ₹60 and ₹40 the assistant uses when it needs an example. */
const EXAMPLE = {
  today: { total: "₹100", first: "₹60", size: 60, note: "Two made-up funds" },
  fall: { total: "₹94", first: "₹54", size: 54, note: "₹6 less, down 6%" },
} as const;

/** Shows what a what-if is by letting someone try one, before Kosh asks them for anything. */
function Example() {
  const [at, setAt] = useState<keyof typeof EXAMPLE>("today");
  const shown = EXAMPLE[at];
  return (
    <section className="panel welcome-example" aria-labelledby="example">
      <h2 id="example">Try a made-up example</h2>
      <Segmented
        label="Example"
        value={at}
        onChange={setAt}
        options={[
          ["today", "Today"],
          ["fall", "If Fund A fell 10%"],
        ]}
      />
      <div aria-live="polite" data-what-if={at === "fall"}>
        <strong className="hero">{shown.total}</strong>
        <p>{shown.note}</p>
      </div>
      <Strip
        scale={100}
        parts={[
          { id: "a", label: "Fund A", size: shown.size, colour: "var(--c1)" },
          { id: "b", label: "Fund B", size: 40, colour: "var(--c2)" },
        ]}
      />
      <dl className="facts">
        <div>
          <dt>
            <span className="key" style={{ background: "var(--c1)" }} />
            Fund A
          </dt>
          <dd>{shown.first}</dd>
        </div>
        <div>
          <dt>
            <span className="key" style={{ background: "var(--c2)" }} />
            Fund B
          </dt>
          <dd>₹40</dd>
        </div>
      </dl>
    </section>
  );
}

function Start({
  title,
  detail,
  primary = false,
  busy,
  onClick,
}: {
  title: string;
  detail: string;
  primary?: boolean;
  busy: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className={primary ? "start main" : "start"}
      disabled={busy}
      onClick={onClick}
    >
      <span>
        <strong>{title}</strong>
        <small>{detail}</small>
      </span>
      <ArrowRight size={20} aria-hidden="true" />
    </button>
  );
}

export function Welcome({
  state,
  onStart,
  onOpened,
}: {
  state: State;
  onStart: () => Promise<void>;
  /** A sample or an older book was opened, so setup is over. */
  onOpened: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = (action: () => Promise<void>) => () => {
    setBusy(true);
    setError("");
    action()
      .catch((cause: Error) => setError(cause.message))
      .finally(() => setBusy(false));
  };
  const untouched = state.setup.mode === "unselected" && !state.sources.length;
  return (
    <main id="main-content" className="welcome" tabIndex={-1}>
      <div className="welcome-start">
        <p className="wordmark">
          <Mark size={28} /> Kosh
        </p>
        <h1 tabIndex={-1}>A private workspace for your investments</h1>
        <p className="muted">
          Record what you own, try what-ifs on it and test rules on past prices.
          Kosh is for learning. It never places a trade or tells you what to
          buy.
        </p>
        <div className="starts">
          {state.has_legacy ? (
            <Start
              primary
              title="Open my existing book"
              detail="Kosh found one in this folder, in an older format"
              busy={busy}
              onClick={run(async () => {
                await request("/attach", {});
                await onOpened();
              })}
            />
          ) : (
            <Start
              primary
              title="Set up my book"
              detail="Add what you own, or start without it"
              busy={busy}
              onClick={run(onStart)}
            />
          )}
          {untouched && !state.has_legacy && (
            <Start
              title="Look around a sample"
              detail="Made-up investments, never mixed with yours"
              busy={busy}
              onClick={run(async () => {
                await request("/sample", {
                  persona: "combined",
                  expected_revision: state.setup.revision,
                  open_overview: true,
                });
                await onOpened();
              })}
            />
          )}
        </div>
        {error && <Notice error>{error}</Notice>}
        <p className="muted small">
          What you enter is stored on this computer, not in the cloud.
        </p>
      </div>
      <Example />
    </main>
  );
}
