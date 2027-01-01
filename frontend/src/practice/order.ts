import type { components } from "../schema";

type Schema = components["schemas"];
export type Account = Schema["PracticeAccount"];
export type Order = Schema["PracticeOrder"];
export type Check = Schema["OrderCheck"];
export type Outcome = Order["outcome"];

/** What a person can ask the pretend broker to do with an order, and what they will see. */
export const OUTCOMES: Partial<
  Record<Outcome, { choice: string; hint: string }>
> = {
  fill: {
    choice: "Fill all of it",
    hint: "The usual case. Every unit trades at once.",
  },
  partial: {
    choice: "Fill half, then the rest",
    hint: "Half trades first. You can wait for the rest or cancel it.",
  },
  timeout_after_accept: {
    choice: "Lose the reply",
    hint: "The order arrives, but you don’t hear back until you check again.",
  },
  refuse: {
    choice: "Refuse it",
    hint: "The broker says no, and no money moves.",
  },
};

export const units = (count: string) =>
  `${count} ${count === "1" ? "unit" : "units"}`;

/** “Buying” while it is open, “Bought” for what was filled, and “Buy” when nothing was. */
export function title({ side, open, filled, units: asked }: Order) {
  const buying = side === "buy";
  if (open) return `${buying ? "Buying" : "Selling"} ${units(asked)}`;
  return Number(filled)
    ? `${buying ? "Bought" : "Sold"} ${units(filled)}`
    : `${buying ? "Buy" : "Sell"} ${units(asked)}`;
}

export function status(order: Order) {
  const { filled, units: asked } = order;
  return {
    queued: "Not sent yet",
    accepted: "Sent",
    unknown: "No reply yet",
    partial: `${filled} of ${asked} filled`,
    filled: "Filled",
    cancelled: Number(filled)
      ? `Cancelled after ${filled} of ${asked}`
      : "Cancelled",
    refused: "Refused",
  }[order.status];
}

/** A number of units worth asking the server about. */
export const countable = (value: string) =>
  /^\d{1,9}(\.\d{1,8})?$/.test(value.trim()) && Number(value) > 0;
