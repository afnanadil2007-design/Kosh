import { useCallback, useEffect, useRef, useState } from "react";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import type { components } from "../schema";
import { day, time } from "../ui/format";

export type ResearchState = components["schemas"]["ResearchOverview"];

/** The only company whose public listing Kosh has verified for news. */
export const COVERED = "ISIN:INE009A01021";
const SIX_HOURS = 6 * 60 * 60 * 1000;
export const moment = (value: string) => `${day(value)}, ${time(value)}`;

/**
 * Saved research, kept current without asking anyone for anything new: it rereads this book while
 * a check is running, and drops headlines when the time Kosh may keep them runs out.
 */
export function useResearch(state: State) {
  const [data, setData] = useState<ResearchState | null>(null);
  const [error, setError] = useState("");
  const reading = useRef<AbortController | null>(null);
  const read = useCallback(async () => {
    reading.current?.abort();
    const mine = (reading.current = new AbortController());
    try {
      const next = await request<ResearchState>(
        "/research",
        undefined,
        mine.signal,
      );
      setData(next);
      setError("");
    } catch (cause) {
      if (!mine.signal.aborted) setError((cause as Error).message);
    }
  }, []);
  useEffect(() => {
    void read();
    return () => reading.current?.abort();
  }, [read, state.setup.book_id, state.setup.revision]);

  const running = data?.tasks.find((task) => task.status === "refreshing");
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => void read(), 500);
    return () => clearInterval(timer);
  }, [running, read]);

  const expires = data?.marketaux?.cache_expires_at;
  useEffect(() => {
    if (!expires) return;
    const timer = setTimeout(
      () => {
        setData(
          (now) =>
            now && {
              ...now,
              articles: now.articles.filter(
                (item) => item.edition !== "marketaux-private",
              ),
            },
        );
        void read();
      },
      Math.max(0, Date.parse(expires) - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [expires, read]);
  return { data, error, setError, read, running };
}

/** Repeats the news check every six hours, only while this page stays open. */
export function useSchedule(
  read: () => Promise<void>,
  onStop: (why: string) => void,
) {
  const [on, setOn] = useState(false);
  const stop = useRef(onStop);
  stop.current = onStop;
  useEffect(() => {
    if (!on) return;
    const life = new AbortController();
    const check = async () => {
      try {
        const now = await request<ResearchState>(
          `/research?instrument=${encodeURIComponent(COVERED)}`,
          undefined,
          life.signal,
        );
        if (!now.marketaux?.schedule_allowed) {
          setOn(false);
          stop.current("The six-hour checks stopped. News access has changed.");
        } else if (now.allowance.remaining_refreshes > 1) {
          await request(
            "/research/refresh",
            {
              kind: "news",
              instrument: COVERED,
              confirm_issuer: true,
              scheduled: true,
            },
            life.signal,
          );
        } else
          stop.current("Skipped a check, to keep one for you to use today.");
        await read();
      } catch (cause) {
        if (life.signal.aborted) return;
        setOn(false);
        stop.current((cause as Error).message);
      }
    };
    const timer = setInterval(() => void check(), SIX_HOURS);
    return () => {
      life.abort();
      clearInterval(timer);
    };
  }, [on, read]);
  return [on, setOn] as const;
}
