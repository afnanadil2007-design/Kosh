import { useEffect, useReducer, useState } from "react";
import { request } from "../shared/api";
import type { Run } from "../shared/types";

/** A finished test never changes, so a few recent ones are kept instead of read again. */
const records = new Map<string, Run>();
const KEPT = 3;

export function remember(run: Run) {
  records.set(run.id, run);
  if (records.size > KEPT) records.delete(records.keys().next().value!);
}

/** The full frozen record behind a report: every day, every trade and every setting. */
export function useRecord(id: string | undefined) {
  const [, redraw] = useReducer((count: number) => count + 1, 0);
  const [attempt, retry] = useReducer((count: number) => count + 1, 0);
  const [error, setError] = useState("");
  useEffect(() => {
    if (!id || records.has(id)) return;
    const stop = new AbortController();
    setError("");
    request<Run>(
      `/experiments/${encodeURIComponent(id)}`,
      undefined,
      stop.signal,
    )
      .then((run) => {
        remember(run);
        redraw();
      })
      .catch((cause: Error) => {
        if (!stop.signal.aborted) setError(cause.message);
      });
    return () => stop.abort();
  }, [id, attempt]);
  return { record: id ? records.get(id) : undefined, error, retry };
}
