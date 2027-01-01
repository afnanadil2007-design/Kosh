import { useEffect, useRef, useState } from "react";

/**
 * Loads a result for the current inputs. Older requests are cancelled, and the last good result
 * stays available while a newer one is on its way, so a dragged slider never blanks the page.
 */
export function useLatest<T>(
  key: string | null,
  load: (signal: AbortSignal) => Promise<T>,
  initial?: T,
) {
  const [settled, setSettled] = useState<{
    key: string | null;
    result?: T;
    error: string;
  }>({ key: initial === undefined ? null : key, result: initial, error: "" });
  const [attempt, setAttempt] = useState(0);
  const latest = useRef(load);
  useEffect(() => {
    latest.current = load;
  });
  const done = settled.key === key;

  useEffect(() => {
    if (key === null || done) return;
    const stop = new AbortController();
    // Skips most steps of a drag, and is still too short to notice after a click.
    const timer = window.setTimeout(() => {
      latest
        .current(stop.signal)
        .then((result) => {
          if (!stop.signal.aborted) setSettled({ key, result, error: "" });
        })
        .catch((error: unknown) => {
          if (stop.signal.aborted) return;
          setSettled((last) => ({
            ...last,
            key,
            error:
              error instanceof Error
                ? error.message
                : "Kosh couldn’t work this out.",
          }));
        });
    }, 60);
    return () => {
      window.clearTimeout(timer);
      stop.abort();
    };
  }, [key, done, attempt]);

  return {
    result: key === null ? undefined : settled.result,
    error: done ? settled.error : "",
    /** False while the shown result belongs to earlier inputs. */
    current: key !== null && done && !settled.error,
    pending: key !== null && !done,
    retry: () => {
      setSettled((last) => ({ ...last, key: null, error: "" }));
      setAttempt((count) => count + 1);
    },
  };
}
