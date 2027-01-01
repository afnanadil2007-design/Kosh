import type { State } from "../shared/types";

export type Balance = State["allocation"][number] & { name: string };
export const CASH = "Cash";
const slots = 4;

/** Every balance with the name the server verified, or its identifier when it couldn't. */
export function balances(state: State): Balance[] {
  const names = new Map(
    state.portfolio.holdings.map((item) => [item.instrument, item.name]),
  );
  return state.allocation.map((row) => ({
    ...row,
    name: names.get(row.instrument) ?? row.instrument,
  }));
}

/**
 * A colour belongs to a holding, not to its rank, so sorting or changing the view never repaints
 * it. Amber is kept for what is named as gold. After four others, holdings share one neutral tone
 * and are told apart by their labels.
 */
export function colours(state: State): (instrument: string) => string {
  const gold = new Set(
    balances(state)
      .filter((row) => /\bgold\b/i.test(row.name))
      .map((row) => row.instrument),
  );
  const order = state.allocation
    .map((row) => row.instrument)
    .filter((id) => id !== CASH && !gold.has(id))
    .sort();
  return (instrument) => {
    if (instrument === CASH) return "var(--c-cash)";
    if (gold.has(instrument)) return "var(--c-gold)";
    const slot = order.indexOf(instrument);
    return slot < 0 || slot >= slots ? "var(--c-other)" : `var(--c${slot + 1})`;
  };
}
