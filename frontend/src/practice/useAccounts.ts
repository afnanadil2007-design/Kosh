import { useCallback, useEffect, useRef, useState } from "react";
import { request } from "../shared/api";
import type { Account } from "./order";

/** The pretend broker answers about the same order at most once a second. */
const PAUSE = 1050;

/** The practice accounts in this book, with every order in them. */
export function useAccounts() {
  const [accounts, setAccounts] = useState<Account[] | null>(null);
  const [error, setError] = useState("");
  const latest = useRef(0);
  const asked = useRef(0);

  /** Keeps only the newest answer when two arrive out of order. */
  const read = useCallback(async (path: string, body?: unknown) => {
    const turn = ++latest.current;
    const book = await request<{ accounts: Account[] }>(path, body);
    if (turn === latest.current) setAccounts(book.accounts);
    setError("");
  }, []);
  const load = useCallback(
    () =>
      read("/paper").catch((cause: Error) => {
        setError(cause.message);
      }),
    [read],
  );
  useEffect(() => {
    void load();
    // Something may have been ordered in another window meanwhile.
    const again = () => void load();
    window.addEventListener("focus", again);
    return () => window.removeEventListener("focus", again);
  }, [load]);

  /** Sends what is waiting and reads the result. `again` asks about an order already sent. */
  const settle = useCallback(
    async (again = false) => {
      const wait = again ? asked.current + PAUSE - Date.now() : 0;
      if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
      await read("/paper/update", {});
      asked.current = Date.now();
    },
    [read],
  );
  return { accounts, error, load, settle };
}
