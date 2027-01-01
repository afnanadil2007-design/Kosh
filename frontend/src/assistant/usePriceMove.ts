import type { components } from "../schema";
import { useLatest } from "../app/useLatest";
import { request } from "../shared/api";

export type PriceMove = components["schemas"]["PriceMoveResult"];

/** A what-if on recorded prices. The server does the arithmetic; the browser only draws it. */
export function usePriceMove(
  moves: Record<string, string>,
  revision: number,
  initial?: PriceMove,
) {
  const entries = Object.entries(moves).sort(([a], [b]) => (a < b ? -1 : 1));
  return useLatest<PriceMove>(
    entries.length ? JSON.stringify([revision, entries]) : null,
    (signal) =>
      request("/prices/preview", { base_revision: revision, moves }, signal),
    initial,
  );
}
