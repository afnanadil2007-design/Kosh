import { useState } from "react";
import { useStore } from "../app/store";
import { useLatest } from "../app/useLatest";
import { workspace, type OrderDraft } from "../app/workspace";
import { request, sameRequest } from "../shared/api";
import { Field, Notice } from "../shared/controls";
import { inr, naming, percent } from "../ui/format";
import { Segmented } from "../ui/Segmented";
import {
  countable,
  OUTCOMES,
  units as counted,
  type Account,
  type Check,
  type Order,
  type Outcome,
} from "./order";

const outcomes = Object.entries(OUTCOMES) as [
  Outcome,
  { choice: string; hint: string },
][];

/** One order. The server costs it and runs the account's risk check while it is being typed. */
export function Ticket({
  account,
  onPlaced,
}: {
  account: Account;
  onPlaced: (order: Order) => Promise<void>;
}) {
  const { order: draft } = useStore(workspace);
  const change = (next: Partial<OrderDraft>) =>
    workspace.set({ order: { ...draft, ...next } });
  const [placing] = useState(sameRequest);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const selling = draft.side === "sell";
  const choices = selling
    ? account.investments.filter((item) => Number(item.units))
    : account.investments;
  const picked =
    choices.find((item) => item.instrument === draft.instrument) ?? choices[0];
  const typed = countable(draft.units);
  const asked = picked && {
    instrument: picked.instrument,
    side: draft.side,
    // Before a number is typed, one step is enough to learn how many are possible.
    quantity: typed ? draft.units.trim() : picked.step,
  };
  const { cash, held_back, paused } = account;
  const {
    result: check,
    error: unchecked,
    current,
  } = useLatest<Check>(
    asked
      ? JSON.stringify([account.id, asked, cash, held_back, paused, picked])
      : null,
    (signal) =>
      request<Check>(`/paper/${account.id}/check`, asked ?? undefined, signal),
  );
  const problem =
    draft.units && !typed
      ? "Enter how many units, such as 10."
      : typed && !paused && current
        ? check?.problems.join(" ")
        : "";
  const ready = typed && current && !!check && !check.problems.length;
  const outcome = OUTCOMES[draft.outcome] ?? OUTCOMES.fill!;
  const whole =
    draft.outcome === "partial" && typed && draft.units.trim() === picked?.step;

  async function place() {
    if (!asked || !ready) return;
    setBusy(true);
    setError("");
    const fields = {
      ...asked,
      as_of: account.market_date,
      fixture: draft.outcome,
    };
    try {
      const order = await request<Order>(`/paper/${account.id}/orders`, {
        ...fields,
        request_id: placing.identify([account.id, fields]),
      });
      placing.done();
      change({ units: "" });
      await onPlaced(order);
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      className="panel stack ticket"
      data-focus="paper.order"
      data-account={account.id}
      aria-labelledby="ticket"
    >
      <div className="panel-head">
        <h2 id="ticket">Practise an order</h2>
        <div data-field="side">
          <Segmented
            label="Buy or sell"
            value={draft.side}
            options={[
              ["buy", "Buy"],
              ["sell", "Sell"],
            ]}
            onChange={(side) => change({ side })}
          />
        </div>
      </div>
      {paused ? (
        <p className="notice">
          New orders are paused in this account. You can allow them again under
          its balances.
        </p>
      ) : !picked ? (
        <p className="notice">There is nothing to sell yet. Buy a few first.</p>
      ) : (
        <form
          className="stack"
          aria-busy={busy}
          onSubmit={(event) => {
            event.preventDefault();
            void place();
          }}
        >
          <div data-field="instrument">
            <Field label="Investment" hint={`${inr(picked.price)} a unit`}>
              {(props) => (
                <select
                  {...props}
                  value={picked.instrument}
                  onChange={(event) =>
                    change({ instrument: event.target.value })
                  }
                >
                  {choices.map((item) => {
                    const { name, code } = naming(item.instrument, item.name);
                    return (
                      <option key={item.instrument} value={item.instrument}>
                        {code ? `${name}, ${code}` : name}
                      </option>
                    );
                  })}
                </select>
              )}
            </Field>
          </div>
          <div data-field="units">
            <Field label="Units" error={problem}>
              {(props) => (
                <input
                  {...props}
                  inputMode="decimal"
                  autoComplete="off"
                  value={draft.units}
                  onChange={(event) =>
                    change({ units: event.target.value.replaceAll(",", "") })
                  }
                />
              )}
            </Field>
            {check && Number(check.most) > 0 && (
              <div className="shortcuts">
                <button
                  type="button"
                  onClick={() => change({ units: check.most })}
                >
                  {selling ? "Everything you hold" : "As many as you can"}:{" "}
                  {check.most}
                </button>
              </div>
            )}
          </div>
          {typed && check && !unchecked && (
            <dl className="facts" aria-live="polite" aria-busy={!current}>
              <div>
                <dt>
                  {counted(check.units)} at {inr(check.price)}
                </dt>
                <dd>{inr(check.value)}</dd>
              </div>
              <div>
                <dt>Fee, {percent(account.fee_pct)}</dt>
                <dd>{inr(check.fee)}</dd>
              </div>
              <div className="sum">
                <dt>{selling ? "You get" : "You pay"}</dt>
                <dd>{inr(check.total)}</dd>
              </div>
              {!problem && (
                <div>
                  <dt>Cash left to use</dt>
                  <dd>{inr(check.free_after)}</dd>
                </div>
              )}
            </dl>
          )}
          <div data-field="outcome">
            <Field
              label="What the pretend broker does"
              hint={
                whole
                  ? "One unit can’t be split, so all of it fills."
                  : outcome.hint
              }
            >
              {(props) => (
                <select
                  {...props}
                  value={draft.outcome}
                  onChange={(event) =>
                    change({ outcome: event.target.value as Outcome })
                  }
                >
                  {outcomes.map(([key, { choice }]) => (
                    <option key={key} value={key}>
                      {choice}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          </div>
          {(error || unchecked) && <Notice error>{error || unchecked}</Notice>}
          <button className="primary" disabled={!ready || busy}>
            {busy
              ? "Placing…"
              : `${selling ? "Sell" : "Buy"} with pretend money`}
          </button>
        </form>
      )}
    </section>
  );
}
