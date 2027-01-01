import { useCallback, useEffect, useState } from "react";
import type { components } from "../schema";
import { workspace } from "../app/workspace";
import { request } from "../shared/api";
import { Modal } from "../shared/controls";
import { day } from "../ui/format";
import type { Ask } from "./Overview";

type List = components["schemas"]["ActionList"];
type Check = List["actions"][number];

function Item({
  check,
  onAsk,
  onReview,
  full,
}: {
  check: Check;
  full: boolean;
  onAsk: Ask;
  onReview: (status: "reviewed" | "dismissed" | "snoozed" | "open") => void;
}) {
  const open = () => {
    if (check.category === "scenario") workspace.show("explore.goal");
    else if (check.category === "strategy") workspace.go("lab");
    else
      onAsk(
        { ...check.context, action_id: check.id },
        `Explain this review task: ${check.title}`,
      );
  };
  return (
    <article className="check-item">
      <h3>{check.title}</h3>
      <p className="muted">{check.observation}</p>
      {full && (
        <>
          <p>{check.why}</p>
          <details>
            <summary>Evidence and limits</summary>
            <p className="muted small">{check.limitation}</p>
            <p className="muted small">
              From {check.source_refs.join(", ") || "your accepted records"},{" "}
              {day(check.source_date)}. {check.next_step}
            </p>
          </details>
        </>
      )}
      <div className="actions">
        <button type="button" className="text-button" onClick={open}>
          {check.category === "scenario"
            ? "See it in Explore"
            : check.category === "strategy"
              ? "Open Strategy Studio"
              : "Explain this"}
        </button>
        {check.status === "open" ? (
          <>
            <button
              type="button"
              className="text-button muted"
              onClick={() => onReview("reviewed")}
            >
              Done
            </button>
            {full && (
              <>
                <button
                  type="button"
                  className="text-button muted"
                  onClick={() => onReview("snoozed")}
                >
                  Remind me in a week
                </button>
                <button
                  type="button"
                  className="text-button muted"
                  onClick={() => onReview("dismissed")}
                >
                  Dismiss
                </button>
              </>
            )}
          </>
        ) : (
          <button
            type="button"
            className="text-button muted"
            onClick={() => onReview("open")}
          >
            Reopen
          </button>
        )}
      </div>
    </article>
  );
}

/** Things worth a look, found by fixed rules on the accepted records. None of them is advice. */
export function Checks({ revision, onAsk }: { revision: number; onAsk: Ask }) {
  const [data, setData] = useState<List | null>(null);
  const [error, setError] = useState("");
  const [all, setAll] = useState(false);
  const load = useCallback(
    () =>
      request<List>("/actions")
        .then(setData)
        .catch((cause: Error) => setError(cause.message)),
    [],
  );
  useEffect(() => void load(), [load, revision]);
  const change = (path: string, body: object) =>
    void request(path, body)
      .then(load)
      .catch((cause: Error) => setError(cause.message));

  const open = data?.actions.filter((item) => item.status === "open") ?? [];
  const closed = data?.actions.filter((item) => item.status !== "open") ?? [];
  const first = data?.insights_enabled ? open[0] : undefined;
  if (!data?.actions.length && !error) return null;
  const item = (check: Check, full: boolean) => (
    <Item
      key={check.id}
      check={check}
      full={full}
      onAsk={(context, question) => {
        setAll(false);
        onAsk(context, question);
      }}
      onReview={(status) => change(`/actions/${check.id}`, { status })}
    />
  );
  return (
    <section className="panel stack" aria-labelledby="checks">
      <div className="panel-head">
        <h2 id="checks">Worth checking</h2>
        <button
          type="button"
          className="text-button"
          onClick={() => setAll(true)}
        >
          See all {data?.actions.length}
        </button>
      </div>
      {first ? (
        item(first, false)
      ) : (
        <p className="muted">
          {data?.insights_enabled
            ? "Nothing needs a look right now."
            : "Suggestions are turned off."}
        </p>
      )}
      {error && <p className="notice error">{error}</p>}
      {all && data && (
        <Modal title="Worth checking" onClose={() => setAll(false)}>
          <div className="stack">
            <p className="muted">
              Fixed rules look for gaps in your records and plan. They don’t
              tell you what to buy or sell.
            </p>
            {open.map((check) => item(check, true))}
            {closed.length > 0 && (
              <details className="more">
                <summary>Already looked at ({closed.length})</summary>
                {closed.map((check) => item(check, true))}
              </details>
            )}
            {!!data.stale_reviews && (
              <p className="muted small">
                Earlier reviews used records you have since replaced.
              </p>
            )}
            <label className="check">
              <input
                type="checkbox"
                checked={data.insights_enabled}
                onChange={(event) =>
                  change("/actions/insights", { enabled: event.target.checked })
                }
              />
              <span>Show one suggestion on Overview</span>
            </label>
          </div>
        </Modal>
      )}
    </section>
  );
}
