import { useCallback, useState, type ReactNode } from "react";
import { request } from "../shared/api";
import type { Source, State } from "../shared/types";
import { Segmented } from "../ui/Segmented";
import { day } from "../ui/format";
import { ByHand } from "./ByHand";
import { FromFile } from "./FromFile";
import { count } from "./observations";
import { Review } from "./Review";

type Way = "hand" | "file";
const ways = [
  ["hand", "Type them in"],
  ["file", "Import a CSV"],
] as const;

/** Typed records share one account, under another name if a file already uses the usual one. */
const typedAccount = (state: State) =>
  state.sources.some(
    (source) =>
      source.status === "approved" &&
      source.account_id === "manual" &&
      source.provider !== "manual-entry",
  )
    ? "typed-in"
    : "manual";

/**
 * Two ways in, one path through: both make a preview on the server, and only an accepted preview
 * becomes part of the book. The forms stay in place behind the review, so going back keeps what
 * was typed.
 */
export function AddRecords({
  state,
  refresh,
  heading,
  instead,
}: {
  state: State;
  refresh: () => Promise<void>;
  heading: string;
  /** Another way to begin, shown until there is something to review. */
  instead?: ReactNode;
}) {
  const [way, setWay] = useState<Way>("hand");
  const showHand = useCallback(() => setWay("hand"), []);
  const [preview, setPreview] = useState<Source | null>(null);
  const [resumed, setResumed] = useState(false);
  const [done, setDone] = useState("");
  // A finished form starts again empty.
  const [round, setRound] = useState(0);

  const check = async (input: {
    text: string;
    source: string;
    account: string;
    provider?: string;
  }) => {
    setDone("");
    const source = await request<Source>("/sources", {
      text: input.text,
      provider: input.provider ?? "canonical-csv",
      source_id: input.source.trim(),
      account_id: input.account.trim(),
      captured_at: new Date().toISOString(),
    });
    if (source.status === "approved") {
      setDone(
        `You already saved these records on ${day(source.created_at)}. Nothing was added twice.`,
      );
      return;
    }
    setResumed(false);
    setPreview(source);
  };
  const waiting = state.sources.filter(
    (source) => source.status === "staged" && source.id !== preview?.id,
  );
  return (
    <>
      <section
        className="panel stack add-records"
        aria-label={heading}
        data-focus="sources.add"
      >
        {preview && (
          <Review
            state={state}
            source={preview}
            back={resumed ? "Discard" : "Go back and change"}
            onAccepted={async () => {
              await refresh();
              setDone(
                `Saved ${count(preview.observations.length, "record")} to your book.`,
              );
              setPreview(null);
              setRound(round + 1);
            }}
            onDiscarded={async () => {
              await refresh();
              setPreview(null);
            }}
          />
        )}
        <div className="stack" hidden={!!preview}>
          <div className="panel-head">
            <h2>{heading}</h2>
            <Segmented
              label="How to add them"
              options={ways}
              value={way}
              onChange={setWay}
            />
          </div>
          <p role="status" className={done ? "notice" : "sr-only"}>
            {done}
          </p>
          {waiting.map((source) => (
            <div key={source.id} className="notice waiting">
              <p>
                <strong>{source.source_id}</strong> is waiting for you to check{" "}
                {count(source.observations.length, "record")}.
              </p>
              <button
                type="button"
                className="secondary"
                onClick={() => {
                  setDone("");
                  setResumed(true);
                  setPreview(source);
                }}
              >
                Check them
              </button>
            </div>
          ))}
          <div hidden={way !== "hand"} key={`hand-${round}`}>
            <ByHand
              account={typedAccount(state)}
              onReady={check}
              onFilled={showHand}
            />
          </div>
          <div hidden={way !== "file"} key={`file-${round}`}>
            <FromFile onReady={check} />
          </div>
        </div>
      </section>
      {!preview && instead}
    </>
  );
}
