import { useStore } from "../app/store";
import { useLatest } from "../app/useLatest";
import { workspace } from "../app/workspace";
import { preview, request } from "../shared/api";
import type { PageContext, State } from "../shared/types";
import { TaskForm } from "../shared/controls";
import { HoldingName } from "../ui/Holding";
import { Range } from "../ui/Range";
import { Strip } from "../ui/Strip";
import { inr, naming, percent, signed } from "../ui/format";
import { balances, CASH, colours } from "../ui/holdings";

/** A share is a whole number of millionths of a percent, so shares add up without surprises. */
const STEPS = 1_000_000;
const FULL = 100 * STEPS;
const text = (steps: number) => String(steps / STEPS);
/** Two decimals are plenty to read. The exact share is what gets calculated. */
const shown = (steps: number) => Math.round(steps / (STEPS / 100)) / 100;

export function MixMode({
  state,
  weights: chosen,
  onChange,
  refresh,
  onAsk,
}: {
  state: State;
  /** The shares being tried, or null for the recorded ones. Cash is left out while they are over 100%. */
  weights: Record<string, string> | null;
  onChange: (weights: Record<string, string> | null) => void;
  refresh: () => Promise<void>;
  onAsk: (context: PageContext, question?: string) => void;
}) {
  const { instrument } = useStore(workspace);
  const rows = balances(state);
  const investments = rows.filter((row) => row.instrument !== CASH);
  const paint = colours(state);
  const total = Number(state.portfolio.equity.value ?? 0);
  const weights = Object.fromEntries(
    investments.map((row) => [
      row.instrument,
      Math.round(
        chosen
          ? Number(chosen[row.instrument] ?? 0) * STEPS
          : (Number(row.value ?? 0) / (total || 1)) * FULL,
      ),
    ]),
  );
  const used = Object.values(weights).reduce((sum, value) => sum + value, 0);
  const cash = FULL - used;
  const complete = state.portfolio.equity.value !== null && rows.length > 1;
  const sent = {
    ...Object.fromEntries(
      Object.entries(weights).map(([id, value]) => [id, text(value)]),
    ),
    [CASH]: text(cash),
  };
  const { result, error, current, pending, retry } = useLatest(
    complete && chosen && cash >= 0
      ? JSON.stringify([state.setup.revision, sent])
      : null,
    (signal) =>
      preview(
        state.plan,
        sent,
        signal,
        "allocation",
        false,
        state.setup.revision,
      ),
  );
  const proposed = new Map(
    result?.allocation?.map((row) => [row.instrument, row]),
  );

  if (!complete)
    return (
      <section className="panel empty" data-focus="explore.mix">
        <h2>A mix needs every value</h2>
        <p>
          Kosh compares shares of one total, so each holding needs a price and
          cash needs a recorded balance.
        </p>
        <a className="secondary" href="#sources">
          See what is missing
        </a>
      </section>
    );
  return (
    <div className="split" data-focus="explore.mix">
      <section className="panel stack" aria-labelledby="mix-result">
        <div className="panel-head">
          <h2 id="mix-result">Now and what if</h2>
          <span className="tag plan">Nothing is saved</span>
        </div>
        <div className="compare-strips" aria-busy={pending}>
          <span>Recorded</span>
          <Strip
            scale={total}
            parts={rows.map((row) => ({
              id: row.instrument,
              label: naming(row.instrument, row.name).name,
              size: Number(row.value ?? 0),
              colour: paint(row.instrument),
            }))}
          />
          <span>What if</span>
          <Strip
            scale={FULL}
            parts={rows.map((row) => ({
              id: row.instrument,
              label: naming(row.instrument, row.name).name,
              size:
                row.instrument === CASH
                  ? Math.max(0, cash)
                  : (weights[row.instrument] ?? 0),
              colour: paint(row.instrument),
            }))}
          />
        </div>
      </section>
      <section className="panel stack controls" aria-labelledby="mix-controls">
        <div className="panel-head">
          <h2 id="mix-controls">Your split</h2>
          <button
            type="button"
            className="text-button"
            disabled={!chosen}
            onClick={() => onChange(null)}
          >
            Reset
          </button>
        </div>
        {investments.map((row) => {
          const id = `mix-${row.instrument}`;
          const value = shown(weights[row.instrument] ?? 0);
          const set = (next: number) => {
            const changed = {
              ...weights,
              [row.instrument]: Math.round(
                Math.min(100, Math.max(0, next || 0)) * STEPS,
              ),
            };
            const rest =
              FULL - Object.values(changed).reduce((sum, item) => sum + item);
            onChange(
              Object.fromEntries(
                Object.entries(
                  rest < 0 ? changed : { ...changed, [CASH]: rest },
                ).map(([id, share]) => [id, text(share)]),
              ),
            );
          };
          return (
            <div
              key={row.instrument}
              className="move"
              data-selected={instrument === row.instrument}
            >
              <label htmlFor={id}>
                <HoldingName id={row.instrument} name={row.name} />
              </label>
              <span className="unit-input">
                <input
                  type="number"
                  aria-label={`${naming(row.instrument, row.name).name}, share in percent`}
                  min={0}
                  max={100}
                  step="any"
                  value={value}
                  onChange={(event) => set(event.target.valueAsNumber)}
                />
                <span aria-hidden="true">%</span>
              </span>
              <Range
                id={id}
                min={0}
                max={100}
                step={1}
                value={value}
                onChange={(event) => set(event.target.valueAsNumber)}
              />
            </div>
          );
        })}
        <p className="cash-rest" data-over={cash < 0}>
          <span>Cash takes the rest</span>
          <strong className="num">{percent(String(shown(cash)))}</strong>
        </p>
        {cash < 0 && (
          <p className="notice error" role="alert">
            These add up to {percent(String(shown(used)))}. Lower something by{" "}
            {percent(String(shown(-cash)))}.
          </p>
        )}
        {error && (
          <div className="notice error" role="alert">
            <p>{error}</p>
            <button type="button" className="text-button" onClick={retry}>
              Try again
            </button>
          </div>
        )}
        {chosen && current && cash >= 0 && (
          <div className="stack-s">
            <TaskForm
              secondary
              submit="Save this what-if"
              onSubmit={async () => {
                await request("/scenarios", {
                  plan: state.plan,
                  kind: "allocation",
                  weights: sent,
                  name: "Different mix",
                  base_revision: state.setup.revision,
                });
                await refresh();
              }}
            />
            <button
              type="button"
              className="text-button"
              onClick={() =>
                onAsk(
                  { chart: "allocation" },
                  "What should I look at when comparing a different mix?",
                )
              }
            >
              Ask about mixes
            </button>
          </div>
        )}
      </section>
      <section className="panel detail" aria-label="Each holding">
        <div
          className="table-wrap"
          role="region"
          aria-label="Changes by holding"
          tabIndex={0}
        >
          <table>
            <thead>
              <tr>
                <th scope="col">Holding</th>
                <th scope="col" className="num">
                  Recorded
                </th>
                <th scope="col" className="num">
                  What if
                </th>
                <th scope="col" className="num">
                  Difference
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const next = proposed.get(row.instrument);
                return (
                  <tr key={row.instrument}>
                    <th scope="row">
                      <span
                        className="key"
                        style={{ background: paint(row.instrument) }}
                      />
                      <HoldingName id={row.instrument} name={row.name} />
                    </th>
                    <td className="num">
                      {inr(row.value)}
                      <small>{percent(row.share_pct)}</small>
                    </td>
                    <td className="num">
                      {next
                        ? inr(next.proposed)
                        : chosen
                          ? "—"
                          : inr(row.value)}
                    </td>
                    <td className="num">
                      {next?.delta
                        ? signed(next.delta)
                        : chosen
                          ? "—"
                          : "No change"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="small quiet">
          The total stays at {inr(state.portfolio.equity.value)}. Costs and tax
          of a real change are not included.
        </p>
      </section>
    </div>
  );
}
