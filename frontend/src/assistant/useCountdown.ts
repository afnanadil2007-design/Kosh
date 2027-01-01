import { useEffect, useState } from "react";

const left = (until: number | null | undefined) =>
  until ? Math.max(0, Math.ceil(until - Date.now() / 1000)) : 0;

/** Whole seconds until a server time, or 0. It stops ticking once it gets there. */
export function useCountdown(until: number | null | undefined) {
  const [, tick] = useState(0);
  const seconds = left(until);
  const waiting = seconds > 0;
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => tick((count) => count + 1), 1000);
    return () => window.clearInterval(timer);
  }, [waiting, until]);
  return seconds;
}
