import type { State } from "../shared/types";
import { day, inr, signed } from "../ui/format";
import { HoldingName } from "../ui/Holding";
import { CASH, colours } from "../ui/holdings";
import { Strip } from "../ui/Strip";
import type { Account } from "./order";

/** What the practice account is worth and what it is made of. */
export function Summary({
  state,
  account,
  accounts,
  onSwitch,
  onOpenTest,
  onPause,
  onAnother,
}: {
  state: State;
  account: Account;
  accounts: Account[];
  onSwitch: (id: string) => void;
  onOpenTest?: () => void;
  onPause: (paused: boolean) => void;
  onAnother: () => void;
}) {
  const paint = colours(state);
  const held = account.investments.filter((item) => Number(item.units));
  const waiting = Number(account.held_back) > 0;
  const rows = [
    ...held.map((item) => ({
      id: item.instrument,
      name: item.name,
      detail: `${item.units} at ${inr(item.price)}`,
      value: item.value,
    })),
    {
      id: CASH,
      name: "Pretend cash",
      detail: waiting
        ? `${inr(account.held_back)} of it is set aside for open orders`
        : "",
      value: account.cash,
    },
  ];
  return (
    <section
      className="panel stack"
      data-focus="paper.account"
      aria-labelledby="practice-value"
    >
      <div className="panel-head">
        <h2 id="practice-value">
          {accounts.length > 1 ? "What it’s worth" : account.name}
        </h2>
        {accounts.length > 1 && (
          <select
            aria-label="Practice account"
            value={account.id}
            onChange={(event) => onSwitch(event.target.value)}
          >
            {accounts.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </select>
        )}
        <span className="tag plan">Pretend money</span>
      </div>
      <div className="stack-s">
        <strong className="hero">{inr(account.value)}</strong>
        <p>
          {Number(account.change) ? (
            <>
              {signed(account.change)} since you started with{" "}
              {inr(account.started_with)}. That is what the fees came to.
            </>
          ) : (
            <span className="muted">
              All of it is there to practise with. Place an order to see what
              changes.
            </span>
          )}
        </p>
      </div>
      <Strip
        scale={Number(account.value)}
        parts={rows.map((row) => ({
          id: row.id,
          label: row.name,
          size: Number(row.value),
          colour: paint(row.id),
        }))}
      />
      <ul className="rows balances">
        {rows.map((row) => (
          <li key={row.id}>
            <span
              className="key"
              style={{ background: paint(row.id) }}
              aria-hidden="true"
            />
            <span>
              <HoldingName id={row.id} name={row.name} />
              {row.detail && <small>{row.detail}</small>}
            </span>
            <strong className="num">{inr(row.value)}</strong>
          </li>
        ))}
      </ul>
      <p className="small quiet">
        {account.synthetic ? "Made-up sample prices" : "Past prices"} from{" "}
        {day(account.market_date)}. They don’t move, so fees are the only thing
        that changes the total.
      </p>
      <div className="actions practice-more">
        {onOpenTest && (
          <button type="button" className="text-button" onClick={onOpenTest}>
            See the strategy test
          </button>
        )}
        <button
          type="button"
          className="text-button"
          onClick={() => onPause(!account.paused)}
        >
          {account.paused ? "Allow new orders" : "Pause new orders"}
        </button>
        <button type="button" className="text-button" onClick={onAnother}>
          Start another account
        </button>
      </div>
    </section>
  );
}
