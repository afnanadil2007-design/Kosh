import { workspace } from "../app/workspace";
import type { PageContext, State } from "../shared/types";
import { day, inr, percent, signed } from "../ui/format";
import { CASH } from "../ui/holdings";
import { Allocation } from "./Allocation";
import { Brief } from "./Brief";
import { Checks } from "./Checks";
import { GoalSummary, NoGoal } from "./GoalSummary";

export type Ask = (context: PageContext, question?: string) => void;

function Position({ state, onAsk }: { state: State; onAsk: Ask }) {
  const { equity, known_subtotal, cash, period, performance } = state.portfolio;
  const whole = equity.value !== null;
  const value = whole ? equity : known_subtotal;
  const investments = state.allocation.filter((row) => row.instrument !== CASH);
  const priced = investments.filter((row) => row.value !== null);
  const dates = priced.map((row) => row.as_of).sort();
  const first = dates[0];
  const last = dates.at(-1);
  return (
    <section
      className="position"
      aria-labelledby="position"
      data-focus="overview.value"
    >
      <div>
        <h2 id="position">
          {whole ? "Everything you’ve recorded" : "What Kosh can price"}
        </h2>
        <strong className="hero">
          {value.value === null ? "Not recorded yet" : inr(value.value)}
        </strong>
        <p className="muted">
          {first && last
            ? first === last
              ? `At prices from ${day(last)}`
              : `At prices from ${day(first)} to ${day(last)}`
            : "No prices recorded"}
          {whole && ", cash included"}
        </p>
        {period && (
          <p>
            <strong
              data-direction={Number(period.return_pct) < 0 ? "down" : "up"}
            >
              {percent(period.return_pct, true)}
            </strong>{" "}
            from {day(period.start)} to {day(period.end)}. That’s{" "}
            {signed(period.gain)}, not counting money you added.
          </p>
        )}
      </div>
      <dl className="facts">
        <div>
          <dt>Investments</dt>
          <dd>
            {priced.length === investments.length
              ? investments.length
              : `${priced.length} of ${investments.length} priced`}
          </dd>
        </div>
        <div>
          <dt>
            Cash
            {cash.value !== null && cash.as_of.slice(0, 10) !== last && (
              <small> from {day(cash.as_of)}</small>
            )}
          </dt>
          <dd>{cash.value === null ? "Not recorded" : inr(cash.value)}</dd>
        </div>
      </dl>
      <details className="more">
        <summary>
          {performance.value === null
            ? "Why there’s no return yet"
            : "About these figures"}
        </summary>
        <p className="muted small">{performance.reason}</p>
        <p className="muted small">
          Kosh uses the last price recorded for each holding and keeps its date.
          A missing value stays unknown and is never counted as zero.
        </p>
        <button
          type="button"
          className="text-button"
          onClick={() =>
            onAsk({ chart: "valuation" }, "What information is missing?")
          }
        >
          Ask what is missing
        </button>
      </details>
    </section>
  );
}

function Movements({ state }: { state: State }) {
  const rows = state.activity
    .filter((row) => row.kind === "deposit" || row.kind === "withdrawal")
    .sort((a, b) => b.date.localeCompare(a.date));
  if (!rows.length) return null;
  return (
    <details className="panel movements">
      <summary>Money in and out ({rows.length})</summary>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th scope="col">Date</th>
              <th scope="col">Type</th>
              <th scope="col" className="num">
                Amount
              </th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row, index) => (
              <tr key={index}>
                <td>{day(row.date)}</td>
                <td>{row.kind === "deposit" ? "Added" : "Taken out"}</td>
                <td className="num">{inr(row.amount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

export function Overview({
  state,
  onAsk,
  onRevise,
}: {
  state: State;
  onAsk: Ask;
  onRevise: () => void;
}) {
  if (!state.active_goal && !state.portfolio.approved_entries && !state.sample)
    return (
      <div className="overview-grid">
        <section className="panel empty" data-focus="overview.value">
          <h2>Start with one balance</h2>
          <p>
            Type in something you own, or import a statement. Your total and how
            it’s split appear here.
          </p>
          <div className="actions">
            <button
              type="button"
              className="primary"
              onClick={() => workspace.go("sources")}
            >
              Add records
            </button>
            <button
              type="button"
              className="text-button"
              onClick={() => onAsk({}, "Show me an example")}
            >
              See an example
            </button>
          </div>
        </section>
        <NoGoal state={state} onAsk={onAsk} onRevise={onRevise} />
      </div>
    );
  return (
    <div className="overview arrivals">
      <div className="panel book">
        <Position state={state} onAsk={onAsk} />
        <Allocation state={state} onAsk={onAsk} />
      </div>
      <div className="overview-grid arrivals">
        <GoalSummary state={state} onAsk={onAsk} onRevise={onRevise} />
        <div className="stack">
          <Checks revision={state.setup.revision} onAsk={onAsk} />
          <Brief state={state} onAsk={onAsk} />
        </div>
      </div>
      <Movements state={state} />
    </div>
  );
}
