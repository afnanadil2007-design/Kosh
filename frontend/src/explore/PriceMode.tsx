import { RotateCcw } from "lucide-react";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import { usePriceMove } from "../assistant/usePriceMove";
import type { State } from "../shared/types";
import { HoldingName } from "../ui/Holding";
import { Range } from "../ui/Range";
import { Strip } from "../ui/Strip";
import { day, inr, naming, percent, percentText, signed } from "../ui/format";
import { balances, CASH, colours } from "../ui/holdings";

export function PriceMode({
  state,
  moves,
  onChange,
}: {
  state: State;
  moves: Record<string, string>;
  onChange: (moves: Record<string, string>) => void;
}) {
  const { instrument } = useStore(workspace);
  const rows = balances(state);
  const investments = rows.filter((row) => row.instrument !== CASH);
  const priced = investments.filter((row) => row.value !== null);
  const paint = colours(state);
  const { result, error, pending, retry } = usePriceMove(
    moves,
    state.setup.revision,
  );
  const total =
    state.portfolio.equity.value ?? state.portfolio.known_subtotal.value;
  const after = new Map(result?.rows.map((row) => [row.instrument, row]));
  const scale = Math.max(
    Number(result?.total_before ?? total ?? 0),
    Number(result?.total_after ?? 0),
  );
  const strip = (changed: boolean) =>
    rows.map((row) => ({
      id: row.instrument,
      label: naming(row.instrument, row.name).name,
      size: Number(
        (changed ? after.get(row.instrument)?.after : null) ?? row.value ?? 0,
      ),
      colour: paint(row.instrument),
    }));

  function move(id: string, value: number) {
    const next = { ...moves };
    if (value) next[id] = percentText(Math.max(-100, Math.min(200, value)));
    else delete next[id];
    onChange(next);
  }
  const everything = (value: number) =>
    onChange(
      Object.fromEntries(
        priced.map((row) => [row.instrument, percentText(value)]),
      ),
    );

  if (!investments.length)
    return (
      <section className="panel empty" data-focus="explore.prices">
        <h2>No investments to move yet</h2>
        <p>Add a holding with a price, and you can try changes to it here.</p>
        <a className="primary" href="#sources">
          Add records
        </a>
      </section>
    );
  return (
    <div className="split" data-focus="explore.prices">
      <section className="panel stack" aria-labelledby="price-result">
        <div className="panel-head">
          <h2 id="price-result">{result ? "What if" : "Recorded today"}</h2>
          {result && <span className="tag plan">Nothing is saved</span>}
        </div>
        <div className="outcome" aria-busy={pending} aria-live="polite">
          <strong className="hero">{inr(result?.total_after ?? total)}</strong>
          {result ? (
            <p>
              <strong
                data-direction={Number(result.change) < 0 ? "down" : "up"}
              >
                {signed(result.change)}
              </strong>{" "}
              {result.change_pct != null &&
                `(${percent(result.change_pct, true)}) `}
              from {inr(result.total_before)}
              {result.includes_cash ? ", cash included" : ""}
            </p>
          ) : (
            <p className="muted">
              Move a slider to see what a different price would do.
            </p>
          )}
        </div>
        <div className="compare-strips">
          <span>Recorded</span>
          <Strip parts={strip(false)} scale={scale} />
          <span>What if</span>
          <Strip parts={strip(true)} scale={scale} />
        </div>
        {error && (
          <div className="notice error" role="alert">
            <p>{error}</p>
            <button type="button" className="text-button" onClick={retry}>
              Try again
            </button>
          </div>
        )}
      </section>
      <section
        className="panel stack controls"
        aria-labelledby="price-controls"
      >
        <div className="panel-head">
          <h2 id="price-controls">Price changes</h2>
          <button
            type="button"
            className="text-button"
            disabled={!Object.keys(moves).length}
            onClick={() => onChange({})}
          >
            <RotateCcw size={15} aria-hidden="true" /> Reset
          </button>
        </div>
        {investments.map((row) => {
          const id = `move-${row.instrument}`;
          const { name } = naming(row.instrument, row.name);
          const value = Number(moves[row.instrument] ?? 0);
          const known = row.value !== null;
          return (
            <div
              key={row.instrument}
              className="move"
              data-entity={row.instrument}
              data-selected={instrument === row.instrument}
            >
              <label htmlFor={id}>
                <HoldingName id={row.instrument} name={row.name} />
              </label>
              <span className="unit-input">
                <input
                  type="number"
                  aria-label={`${name}, change in percent`}
                  min={-100}
                  max={200}
                  step="any"
                  disabled={!known}
                  value={value}
                  onChange={(event) =>
                    move(row.instrument, event.target.valueAsNumber || 0)
                  }
                />
                <span aria-hidden="true">%</span>
              </span>
              {known ? (
                <Range
                  id={id}
                  min={-50}
                  max={50}
                  step={1}
                  origin={0}
                  value={value}
                  aria-valuetext={
                    value ? percent(String(value), true) : "No change"
                  }
                  onChange={(event) =>
                    move(row.instrument, event.target.valueAsNumber)
                  }
                />
              ) : (
                <p id={id} className="small quiet">
                  No price is recorded, so a change can’t be worked out.
                </p>
              )}
            </div>
          );
        })}
        {priced.length > 0 && (
          <div className="shortcuts" role="group" aria-label="Move every price">
            {[-20, -10, 10].map((value) => (
              <button
                key={value}
                type="button"
                onClick={() => everything(value)}
              >
                All {percent(String(value), true)}
              </button>
            ))}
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
                  Change
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => {
                const moved = after.get(row.instrument);
                return (
                  <tr key={row.instrument}>
                    <th scope="row">
                      <span
                        className="key"
                        style={{ background: paint(row.instrument) }}
                      />
                      <HoldingName id={row.instrument} name={row.name} />
                    </th>
                    <td className="num">{inr(row.value)}</td>
                    <td className="num">
                      {row.value === null
                        ? "Unknown"
                        : inr(moved?.after ?? row.value)}
                    </td>
                    <td className="num">
                      {moved?.change ? signed(moved.change) : "No change"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="small quiet">
          Uses balances recorded up to {day(result?.as_of ?? state.as_of)}. This
          is arithmetic on your records, not a prediction.
          {priced.length < investments.length &&
            " Holdings without a recorded price are left out, because unknown is not zero."}
        </p>
      </section>
    </div>
  );
}
