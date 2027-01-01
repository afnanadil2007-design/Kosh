import { useState } from "react";
import { request } from "../shared/api";
import { Modal, TaskForm } from "../shared/controls";
import { COVERED, type ResearchState } from "./useResearch";

/** Says exactly what a check would send and use, before the person starts it. */
export function Refresh({
  kind: what,
  data,
  scheduled,
  onClose,
  onStarted,
}: {
  /** "public" checks one listed company this book doesn’t hold. */
  kind: "news" | "public" | "reference";
  data: ResearchState;
  scheduled: boolean;
  onClose: () => void;
  onStarted: (status: string, repeat: boolean) => Promise<void>;
}) {
  const [repeat, setRepeat] = useState(false);
  const [reuse, setReuse] = useState(true);
  const { allowance } = data;
  const kind = what === "reference" ? what : "news";
  const outside = what === "public";
  const marketaux = kind === "news" && data.news_provider === "marketaux";
  const offline = kind === "reference" && data.mode === "replay";
  const left = allowance.remaining_refreshes;
  return (
    <Modal
      title={kind === "news" ? "Check for news" : "Update the reading list"}
      onClose={onClose}
    >
      <TaskForm
        submit={offline ? "Reload the list" : "Send this request"}
        pending="Starting…"
        beside={
          <button type="button" className="secondary" onClick={onClose}>
            Not now
          </button>
        }
        onSubmit={async () => {
          const { status } = await request<{ status: string }>(
            "/research/refresh",
            {
              kind,
              instrument: marketaux ? COVERED : null,
              use_cache: marketaux || reuse,
              confirm_issuer: marketaux,
              scheduled: marketaux && repeat,
            },
          );
          await onStarted(status, marketaux && repeat);
        }}
      >
        {offline ? (
          <p>
            Kosh reloads the articles that came with it. Nothing leaves this
            computer.
          </p>
        ) : marketaux ? (
          <>
            <p>
              Kosh sends the public stock listing of <strong>Infosys</strong> to
              Marketaux. That can tell Marketaux someone here is interested in
              Infosys. Your balances, goals and notes aren’t sent, and a request
              can’t be taken back once it’s sent.
            </p>
            {outside && (
              <p>
                This book doesn’t hold Infosys. The headlines stay in their own
                list and change nothing in the book.
              </p>
            )}
            <p className="muted">
              It uses up to two of the free requests you share across books. A
              check in the last 15 minutes is reused instead.
            </p>
          </>
        ) : kind === "news" ? (
          <p>
            Kosh asks the US regulator, the SEC, for the public filings of the
            companies it can confirm. No account details or questions of yours
            are sent.
          </p>
        ) : (
          <p>
            Kosh reads its list of public guides from the SEC again and checks
            that they haven’t changed. Nothing about you is sent.
          </p>
        )}
        {kind === "news" && <p className="muted small">{data.news_coverage}</p>}
        <p className="muted small">
          {left} of 2 checks left in this book today.
          {!marketaux &&
            !offline &&
            ` Each makes at most ${allowance.request_calls} requests in ${allowance.seconds} seconds, and costs nothing.`}
        </p>
        {!marketaux && !offline && (
          <label className="tick">
            <input
              type="checkbox"
              checked={reuse}
              onChange={(event) => setReuse(event.target.checked)}
            />
            <span>
              Use a recent answer if there is one (
              {kind === "news" ? "15 minutes" : "24 hours"})
            </span>
          </label>
        )}
        {marketaux &&
          !outside &&
          data.marketaux?.schedule_allowed &&
          !scheduled &&
          left === 2 && (
            <label className="tick">
              <input
                type="checkbox"
                checked={repeat}
                onChange={(event) => setRepeat(event.target.checked)}
              />
              <span>
                Repeat every six hours while this page stays open. One check a
                day is kept for you.
              </span>
            </label>
          )}
      </TaskForm>
    </Modal>
  );
}
