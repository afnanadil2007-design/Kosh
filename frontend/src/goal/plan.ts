import type { Goal, Plan, State } from "../shared/types";
import { day, inr, naming, percent } from "../ui/format";

const NUMBER = /^\d+(\.\d{1,2})?$/;
const UNITS = /^\d+(\.\d{1,8})?$/;

/** What someone typed for an amount, without the ₹ sign, commas or spaces. */
export const amount = (text: string) => text.replace(/[^\d.]/g, "");

/** The same day some years or months later. 31 January plus a month is the last of February. */
export function laterBy(date: string, years: number, months = 0) {
  const [year = 0, month = 1, dayOfMonth = 1] = date.split("-").map(Number);
  const result = new Date(Date.UTC(year + years, month - 1 + months, 1));
  const last = new Date(
    Date.UTC(result.getUTCFullYear(), result.getUTCMonth() + 1, 0),
  ).getUTCDate();
  result.setUTCDate(Math.min(dayOfMonth, last));
  return result.toISOString().slice(0, 10);
}

/** What to correct in each field. The server applies the same limits again. */
export function problems(plan: Plan, state: State) {
  const { target, target_date: date, monthly, annual_return: rate } = plan;
  const growth = Number(rate);
  const cash = Number(state.portfolio.cash.value ?? 0);
  return {
    title: plan.title.trim().length < 2 ? "Give it a short name" : undefined,
    target:
      NUMBER.test(target) && Number(target) > 0
        ? undefined
        : "An amount above zero",
    target_date:
      !date || date < laterBy(state.as_of, 0, 1)
        ? "At least a month from now"
        : date > laterBy(state.as_of, 50)
          ? "Within the next 50 years"
          : undefined,
    monthly: NUMBER.test(monthly) ? undefined : "An amount, or 0",
    annual_return:
      rate.trim() && growth >= -50 && growth <= 30
        ? undefined
        : "Between −50 and 30",
    cash: !NUMBER.test(plan.cash)
      ? "Enter an amount"
      : Number(plan.cash) > cash
        ? `You have ${inr(String(cash))}`
        : undefined,
  };
}

/** A goal has to start from something with a known value. */
export function countable(state: State) {
  return (
    state.portfolio.holdings.some((item) => item.mark.value !== null) ||
    Number(state.portfolio.cash.value ?? 0) > 0
  );
}

/** The same plan without holdings that have since left the book. */
export function heldOnly(plan: Plan, state: State): Plan {
  const held = new Set(state.portfolio.holdings.map((item) => item.instrument));
  return {
    ...plan,
    assignments: Object.fromEntries(
      Object.entries(plan.assignments).filter(([id]) => held.has(id)),
    ),
  };
}

/** What is wrong with the units counted from one holding. */
export function unitsProblem(units: string, held: string) {
  if (!UNITS.test(units)) return "Enter a number";
  return Number(units) > Number(held) ? `You hold ${held}` : undefined;
}

export type Change = { label: string; now: string; next: string };

/** The parts of a new plan that differ from the approved goal, in words. */
export function changes(state: State, goal: Goal, plan: Plan): Change[] {
  const same = (a: string, b: string) => a === b || Number(a) === Number(b);
  const units = (count: string | undefined) =>
    Number(count ?? 0) ? `${Number(count)} units` : "Not counted";
  const names = new Map(
    state.portfolio.holdings.map((item) => [item.instrument, item.name]),
  );
  const before = goal.assignments ?? {};
  const rows: [boolean, Change][] = [
    [
      goal.title === plan.title,
      { label: "Name", now: goal.title, next: plan.title },
    ],
    [
      same(goal.target, plan.target),
      { label: "Amount needed", now: inr(goal.target), next: inr(plan.target) },
    ],
    [
      goal.target_date === plan.target_date,
      {
        label: "Needed by",
        now: day(goal.target_date),
        next: day(plan.target_date),
      },
    ],
    [
      same(goal.monthly, plan.monthly),
      {
        label: "Added each month",
        now: inr(goal.monthly),
        next: inr(plan.monthly),
      },
    ],
    [
      same(goal.annual_return, plan.annual_return),
      {
        label: "Growth a year",
        now: percent(goal.annual_return),
        next: percent(plan.annual_return),
      },
    ],
    ...[
      ...new Set([...Object.keys(before), ...Object.keys(plan.assignments)]),
    ].map((id): [boolean, Change] => {
      const { name, code } = naming(id, names.get(id) ?? id);
      return [
        same(before[id] ?? "0", plan.assignments[id] ?? "0"),
        {
          label: code ?? name,
          now: units(before[id]),
          next: units(plan.assignments[id]),
        },
      ];
    }),
    [
      same(goal.assigned_cash, plan.cash),
      {
        label: "Cash counted",
        now: inr(goal.assigned_cash),
        next: inr(plan.cash),
      },
    ],
  ];
  return rows.filter(([unchanged]) => !unchanged).map(([, row]) => row);
}
