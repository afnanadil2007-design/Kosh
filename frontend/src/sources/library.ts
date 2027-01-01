import type { components } from "../schema";
type Model<K extends keyof components["schemas"]> = components["schemas"][K];
export type SourceDocument = Model<"SourceDocument">;

export async function request<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch(`/api${path}`, {
    signal,
    method: body === undefined ? "GET" : "POST",
    headers:
      body === undefined
        ? {}
        : { "Content-Type": "application/json", "X-Kosh-Local": "1" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const payload: unknown = await response.json();
  if (!response.ok) {
    const error = payload as { error?: string };
    throw new Error(error.error ?? "The request failed. Try again.");
  }
  return payload as T;
}
export const api = {
  library: () => request<Model<"LibraryOverview">>("/library"),
  importDocument: (body: Model<"DocumentInput">) =>
    request<SourceDocument>("/library", body),
  removeDocument: (id: string) =>
    request<{ status: string; policy: string }>(
      `/library/documents/${encodeURIComponent(id)}/remove`,
      {},
    ),
};
