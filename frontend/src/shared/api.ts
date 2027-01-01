import type { State, Plan, Preview } from "./types";

export async function companionFetch(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
  accept?: string,
) {
  try {
    return await fetch(`/api/companion${path}`, {
      method: body === undefined ? "GET" : "POST",
      headers:
        body === undefined
          ? {}
          : {
              "Content-Type": "application/json",
              "X-Kosh-Local": "1",
              ...(accept ? { Accept: accept } : {}),
            },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new Error(
      "Could not reach Kosh. Check that the local server is running and try again.",
    );
  }
}

export async function readJSON<T>(response: Response): Promise<T> {
  if (
    response.status >= 500 ||
    !response.headers.get("content-type")?.includes("application/json")
  )
    throw new Error(
      "Kosh could not complete this request. Try again in a moment.",
    );
  const result = await response.json().catch(() => {
    throw new Error(
      "Kosh returned an unreadable response. Try again in a moment.",
    );
  });
  if (!response.ok)
    throw new Error(result.error ?? "Kosh could not complete this request.");
  return result as T;
}

export async function request<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  return readJSON<T>(await companionFetch(path, body, signal));
}

export const load = () => request<State>("");
export const preview = (
  plan: Plan,
  weights: Record<string, string> = {},
  signal?: AbortSignal,
  kind: "goal" | "allocation" = "goal",
  compareSaved = false,
  baseRevision?: number,
) =>
  request<Preview>(
    "/goals/preview",
    {
      plan,
      weights,
      kind,
      compare_saved: compareSaved,
      base_revision: baseRevision,
    },
    signal,
  );
export function dataStatus(value: string): string {
  return (
    {
      supported: "Observed",
      missing: "Missing data",
      stale: "Last recorded",
      conflicting: "Needs review",
      unsupported: "Not available",
      partial: "Partial",
    }[value] ?? value
  );
}

// getRandomValues is available on a trusted LAN's HTTP test origin.
export function requestId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (byte) =>
    byte.toString(16).padStart(2, "0"),
  ).join("");
}

/**
 * Keeps one identity for the same request until it succeeds. Sending it again after a lost reply
 * then finds the first one instead of acting twice.
 */
export function sameRequest() {
  let sent = { content: "", id: "" };
  return {
    identify(fields: unknown) {
      const content = JSON.stringify(fields);
      if (sent.content !== content) sent = { content, id: requestId() };
      return sent.id;
    },
    done() {
      sent.content = "";
    },
  };
}
