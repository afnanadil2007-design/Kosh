import { useEffect, useState } from "react";
import type { Session } from "../assistant/session";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import type { State } from "../shared/types";
import { time } from "../ui/format";
import { Segmented } from "../ui/Segmented";
import { StatusDetail, StatusLabel } from "../ui/Status";
import { Allow, Withdraw } from "./Permission";

const count = (value: number) => value.toLocaleString("en-IN");

/** Whether questions can leave this computer, why, and what would go with them. */
export function Connection({
  state,
  session,
}: {
  state: State;
  session: Session;
}) {
  const { status, mode } = useStore(session);
  useStore(workspace); // What is selected can keep a question local.
  const [checking, setChecking] = useState(false);
  const now = session.hosted();
  const { checkStatus } = session;
  useEffect(() => void checkStatus(), [checkStatus]);
  const until = status?.available && status.session_expires_at;
  const budget = status?.available ? status.budget : null;
  const permission = status?.connection.permission;

  return (
    <section
      className="panel stack-s"
      data-focus="profile.ai"
      aria-labelledby="ai-connection"
    >
      <div className="panel-head">
        <h2 id="ai-connection">AI connection</h2>
        {now.connection ? (
          <StatusLabel connection={now.connection} />
        ) : (
          <span className="status-label">
            <span
              className="status-dot"
              data-tone={now.state === "on" ? "good" : "quiet"}
              aria-hidden="true"
            />
            {now.label}
          </span>
        )}
      </div>
      {now.connection ? (
        <StatusDetail connection={now.connection} />
      ) : (
        <p role="status">{now.reason}</p>
      )}
      <p className="muted small">
        Lookups, what-ifs, examples and moving between pages never need AI. They
        run on this computer.
      </p>
      {status?.model && status.available && (
        <dl className="facts small-facts">
          <div>
            <dt>Model</dt>
            <dd>
              {status.model}, {status.provider}
            </dd>
          </div>
          {until ? (
            <div>
              <dt>Approved until</dt>
              <dd>{time(until * 1000)}</dd>
            </div>
          ) : null}
          {budget && (
            <div>
              <dt>Left today</dt>
              <dd>
                {count(budget.remaining_calls)} calls,{" "}
                {count(budget.remaining_tokens)} tokens
              </dd>
            </div>
          )}
        </dl>
      )}
      <Segmented
        label="Where questions may go"
        value={mode}
        options={[
          ["auto", "Auto"],
          ["local", "Local only"],
        ]}
        onChange={session.setMode}
      />
      <p className="muted small">
        {mode === "local"
          ? "Nothing you ask leaves this computer."
          : permission === "given"
            ? "Auto answers here first. Other questions may go to the hosted model."
            : "Auto answers here first. Nothing goes to a hosted model until you allow it."}
      </p>
      <details className="more">
        <summary>What a hosted question would send</summary>
        <ul className="plain small">
          <li>Your question, and the few turns before it that it refers to.</li>
          <li>A short list of figures Kosh has already checked.</li>
          <li>
            Never your Journal, documents, statements or the files you imported.
          </li>
        </ul>
        <p className="small muted">
          {state.sample
            ? "Only this fictional sample book can use the hosted model."
            : "Your own book can’t use the hosted model. Only the fictional sample book can."}{" "}
          The key stays in a private file on this computer. It is never typed
          into this page or shown on it.
        </p>
      </details>
      <div className="actions">
        {permission === "needed" && (
          // Turning it on also ends "Local only", here and in every other window.
          <Allow which="ai" onDone={() => session.setMode("auto")} />
        )}
        <button
          type="button"
          className="text-button"
          disabled={checking}
          onClick={() => {
            setChecking(true);
            void checkStatus().finally(() => setChecking(false));
          }}
        >
          {checking ? "Checking…" : "Check the connection again"}
        </button>
        {permission === "given" && (
          <Withdraw which="ai" onDone={() => void checkStatus()} />
        )}
      </div>
    </section>
  );
}
