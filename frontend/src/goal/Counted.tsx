import { useId, useState } from "react";
import type { Plan, State } from "../shared/types";
import { HoldingName } from "../ui/Holding";
import { inr, naming } from "../ui/format";
import { CASH, colours } from "../ui/holdings";
import { amount, unitsProblem } from "./plan";

type Row = {
  id: string;
  name: string;
  detail: string;
  /** Why it can't be counted, if it can't. */
  blocked?: string;
};

/** The holdings and cash a goal starts from. Ticking one counts all of it, and part is possible. */
export function Counted({
  state,
  plan,
  keepsCash,
  cashProblem,
  missing,
  outside,
  onChange,
}: {
  state: State;
  plan: Plan;
  /** The person said to keep their cash apart, so it isn't offered unless they ask. */
  keepsCash: boolean;
  cashProblem?: string;
  /** Nothing is counted yet, and the person tried to go on. */
  missing: boolean;
  outside?: string | null;
  onChange: (change: Partial<Plan>) => void;
}) {
  const id = useId();
  const { holdings, cash } = state.portfolio;
  const paint = colours(state);
  const [withCash, setWithCash] = useState(!keepsCash || Number(plan.cash) > 0);
  // A ticked row stays open while its number is being retyped, even when it is briefly empty.
  const [ticked, setTicked] = useState(
    () =>
      new Set([
        ...holdings
          .map((item) => item.instrument)
          .filter((key) => Number(plan.assignments[key] ?? 0) > 0),
        ...(Number(plan.cash) > 0 ? [CASH] : []),
      ]),
  );
  const held = new Map(holdings.map((item) => [item.instrument, item]));
  const rows: Row[] = [
    ...holdings.map((item) => ({
      id: item.instrument,
      name: item.name,
      detail: inr(item.market_value.value),
      blocked:
        item.mark.value === null
          ? "It has no recorded price, so it can’t count yet."
          : undefined,
    })),
    ...(withCash
      ? [
          {
            id: CASH,
            name: CASH,
            detail: cash.value === null ? "" : inr(cash.value),
            blocked:
              cash.value === null
                ? "Your cash isn’t recorded, so it can’t count yet."
                : Number(cash.value)
                  ? undefined
                  : "You have none recorded.",
          },
        ]
      : []),
  ];
  const count = (key: string, value: string) =>
    onChange(
      key === CASH
        ? { cash: value }
        : { assignments: { ...plan.assignments, [key]: value } },
    );
  const toggle = (key: string, on: boolean) => {
    const next = new Set(ticked);
    if (on) next.add(key);
    else next.delete(key);
    setTicked(next);
    count(
      key,
      on
        ? key === CASH
          ? (cash.value ?? "0")
          : (held.get(key)?.quantity ?? "0")
        : "0",
    );
  };
  return (
    <fieldset className="counted">
      <legend>What counts towards it?</legend>
      <p className="muted small">
        Tick what you would use. Nothing is moved or sold.
      </p>
      <ul className="rows">
        {rows.map((row) => {
          const on = ticked.has(row.id);
          const whole = held.get(row.id)?.quantity ?? cash.value ?? "0";
          const value =
            row.id === CASH ? plan.cash : (plan.assignments[row.id] ?? "0");
          const wrong =
            row.id === CASH ? cashProblem : unitsProblem(value, whole);
          const known = naming(row.id, row.name);
          const label = known.code ?? known.name;
          return (
            <li key={row.id}>
              <label>
                <input
                  type="checkbox"
                  checked={on}
                  disabled={!!row.blocked}
                  onChange={(event) => toggle(row.id, event.target.checked)}
                />
                <span className="key" style={{ background: paint(row.id) }} />
                <HoldingName id={row.id} name={row.name} />
              </label>
              {row.blocked ? (
                <small>{row.blocked}</small>
              ) : on ? (
                <span className="counted-part">
                  <input
                    aria-label={
                      row.id === CASH ? "Cash to count" : `Units of ${label}`
                    }
                    aria-describedby={`${id}-${row.id}`}
                    aria-invalid={wrong ? true : undefined}
                    inputMode="decimal"
                    autoComplete="off"
                    value={value}
                    onChange={(event) =>
                      count(row.id, amount(event.target.value))
                    }
                  />
                  <small
                    id={`${id}-${row.id}`}
                    className={wrong ? "wrong" : undefined}
                  >
                    {wrong ??
                      (row.id === CASH
                        ? `of ${inr(whole)}`
                        : `of ${whole} units`)}
                  </small>
                </span>
              ) : (
                <span className="num muted">{row.detail}</span>
              )}
            </li>
          );
        })}
      </ul>
      {!withCash && (
        <p className="muted small">
          Your cash is left out, as you asked.{" "}
          <button
            type="button"
            className="text-button"
            onClick={() => setWithCash(true)}
          >
            Count some of it
          </button>
        </p>
      )}
      {missing ? (
        <p className="wrong small" role="status">
          Tick at least one holding, or some cash.
        </p>
      ) : (
        outside != null &&
        Number(outside) > 0 && (
          <p className="muted small">
            {inr(outside)} of what you’ve recorded stays outside this goal.
          </p>
        )
      )}
    </fieldset>
  );
}
