import type { components } from "../schema";
import type { Source, State } from "../shared/types";
import { day, inr, naming } from "../ui/format";

export type Observation = Source["observations"][number];
type Column = "quantity" | "price" | "amount" | "basis" | "fee";

const KINDS: Record<string, string> = {
  holding: "Holding",
  position: "Open position",
  cash: "Cash balance",
  quote: "Price",
  deposit: "Money added",
  withdrawal: "Money taken out",
  buy: "Bought",
  sell: "Sold",
  fee: "Fee",
  distribution: "Payout",
  sip: "Planned SIP",
};
const COLUMNS: [Column, string][] = [
  ["quantity", "Units"],
  ["price", "Price"],
  ["amount", "Amount"],
  ["basis", "Cost"],
  ["fee", "Fee"],
];

export const PROVIDERS: Record<string, string> = {
  "kosh-sample": "Made-up sample",
  "manual-entry": "Typed in",
  "canonical-csv": "CSV file",
};

/** The verified name of an investment, or its identifier when Kosh can't confirm one. */
export const nameOf = (state: State, id: string) =>
  naming(id, state.names[id] ?? id);

export function describe(state: State, item: Observation) {
  const kind = KINDS[item.kind] ?? item.kind;
  if (!item.instrument) return { title: kind, detail: null };
  const { name, code } = nameOf(state, item.instrument);
  return {
    title: item.kind === "holding" ? name : `${kind}: ${name}`,
    detail: code,
  };
}

/** Only the columns this file fills in, and prices whenever there is something to price. */
export const columnsFor = (rows: Observation[]) =>
  COLUMNS.filter(([key]) =>
    rows.some(
      (row) => row[key] !== null || (key === "price" && row.kind === "holding"),
    ),
  );

export function cell(item: Observation, key: Column) {
  const value = item[key];
  if (value === null)
    // A holding is expected to have a price, so its absence is said. Cash never has one.
    return item.kind === "holding" && (key === "price" || key === "basis")
      ? "Not given"
      : "";
  if (key === "quantity") return Number(value).toLocaleString("en-IN");
  return item.currency === "INR" ? inr(value) : `${value} ${item.currency}`;
}

/** What two versions of the same record disagree about, in words. */
export function disagreement(
  conflict: components["schemas"]["ObservationConflict"],
) {
  const { existing, incoming } = conflict;
  return COLUMNS.filter(([key]) => existing[key] !== incoming[key]).map(
    ([key, label]) =>
      `${label.toLowerCase()} is ${cell(existing, key) || "blank"} in your book and ${cell(incoming, key) || "blank"} here`,
  );
}

/** “24 Dec 2026”, or the two ends when the records span more than one day. */
export function span(rows: Observation[]) {
  const dates = rows.map((row) => row.provenance.effective_at).sort();
  const first = day(dates[0]);
  const last = day(dates.at(-1));
  return first === last ? first : `${first} to ${last}`;
}

export const count = (number: number, one: string, many = `${one}s`) =>
  `${number.toLocaleString("en-IN")} ${number === 1 ? one : many}`;

const accountOf = ({ provenance: from }: Observation) =>
  JSON.stringify([from.provider, from.account_id]);
const size = (item: Observation) =>
  item.kind === "cash"
    ? cell(item, "amount")
    : `${cell(item, "quantity")} ${item.quantity === "1" ? "unit" : "units"}`;
/** Every record in the book, oldest entry first, which is how the server breaks ties. */
const accepted = (state: State) =>
  state.sources
    .filter((source) => source.status === "approved")
    .reverse()
    .flatMap((source) => source.observations);

/**
 * What accepting one balance would do to the ones already in the book. Within an account the
 * latest date wins. Different accounts are added together, which matters when someone types in
 * a holding and later imports the same one from a file.
 */
export function effect(
  state: State,
  item: Observation,
): { kind: "older" | "replaces" | "adds"; text: string } | null {
  if (item.kind !== "holding" && item.kind !== "cash") return null;
  const same = accepted(state)
    .filter(
      (old) => old.kind === item.kind && old.instrument === item.instrument,
    )
    .sort((a, b) =>
      a.provenance.effective_at.localeCompare(b.provenance.effective_at),
    );
  const here = same.filter((old) => accountOf(old) === accountOf(item)).at(-1);
  if (here) {
    const before = day(here.provenance.effective_at);
    return here.provenance.effective_at > item.provenance.effective_at
      ? {
          kind: "older",
          text: `Older than your record from ${before}, so your total stays the same`,
        }
      : { kind: "replaces", text: `Replaces ${size(here)} from ${before}` };
  }
  const other = same.at(-1);
  return other
    ? {
        kind: "adds",
        text: `Added on top of ${size(other)} from ${other.provenance.source_id}`,
      }
    : null;
}

/** Files with investments but no cash for that account. Until each has it, cash is unknown. */
function withoutCash(state: State) {
  const rows = accepted(state);
  const known = new Set(
    rows.filter((row) => row.kind === "cash").map(accountOf),
  );
  return [
    ...new Set(
      rows
        .filter((row) => row.kind === "holding" && !known.has(accountOf(row)))
        .map((row) => row.provenance.source_id),
    ),
  ];
}

/** What the accepted records can't tell Kosh, and what that leaves out. */
export function gaps(state: State) {
  const { holdings, cash } = state.portfolio;
  const names = (rows: typeof holdings) => {
    const list = rows.map((row) => {
      const { name, code } = nameOf(state, row.instrument);
      return code ?? name;
    });
    return list.length > 2
      ? `${list.slice(0, 2).join(", ")} and ${list.length - 2} more`
      : list.join(" and ");
  };
  const unpriced = holdings.filter((row) => row.mark.value === null);
  const uncosted = holdings.filter((row) => row.basis.value === null);
  const unnamed = holdings.filter((row) => !state.names[row.instrument]);
  const cashless = withoutCash(state);
  const old = holdings
    .filter((row) => row.mark.status === "stale")
    .sort((a, b) => a.mark.as_of.localeCompare(b.mark.as_of));
  return [
    ...(cash.value === null
      ? [
          {
            title: cashless.length
              ? `Cash beside ${cashless.join(" and ")}`
              : "Cash balance",
            detail:
              "Until it’s known, your total leaves cash out. Record 0 if there is none.",
          },
        ]
      : []),
    ...(unpriced.length
      ? [
          {
            title: `A price for ${names(unpriced)}`,
            detail: "Without one, your full total can’t be worked out.",
          },
        ]
      : []),
    ...(old.length
      ? [
          {
            title: "A recent price",
            detail: `The oldest one is from ${day(old[0]!.mark.as_of)}. Add a new record to update it.`,
          },
        ]
      : []),
    ...(uncosted.length
      ? [
          {
            title: `What you paid for ${names(uncosted)}`,
            detail: "Without it, Kosh can’t show a gain or loss.",
          },
        ]
      : []),
    ...(unnamed.length
      ? [
          {
            title: `The company behind ${names(unnamed)}`,
            detail: "Kosh can’t confirm it, so it shows the identifier.",
          },
        ]
      : []),
    ...(holdings.length && state.portfolio.period === null
      ? [
          {
            title: "Your full history",
            detail:
              "Balances alone don’t show how your investments performed over time.",
          },
        ]
      : []),
  ];
}
