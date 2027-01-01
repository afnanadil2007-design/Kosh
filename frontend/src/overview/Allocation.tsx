import { X } from "lucide-react";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import type { State } from "../shared/types";
import { HoldingName } from "../ui/Holding";
import { Segmented } from "../ui/Segmented";
import { Strip } from "../ui/Strip";
import { day, inr, naming, percent, signed } from "../ui/format";
import { balances, CASH, colours, type Balance } from "../ui/holdings";
import type { Ask } from "./Overview";
import { Prism } from "./Prism";

const views = [
  ["mix", "Mix"],
  ["bars", "Bars"],
  ["table", "Table"],
] as const;

function Inspect({
  state,
  row,
  onAsk,
}: {
  state: State;
  row: Balance;
  onAsk: Ask;
}) {
  const holding = state.portfolio.holdings.find(
    (item) => item.instrument === row.instrument,
  );
  const { name, code } = naming(row.instrument, row.name);
  return (
    <section className="inspect" aria-label={`${name} details`}>
      <header>
        <h3>{name}</h3>
        <button
          type="button"
          className="icon-button"
          aria-label={`Close ${name} details`}
          onClick={() => workspace.set({ instrument: null })}
        >
          <X size={16} aria-hidden="true" />
        </button>
      </header>
      {code && (
        <p className="muted small">
          Your record has the identifier {code}, and Kosh has no verified name
          for it. It won’t guess one.
        </p>
      )}
      <dl className="facts">
        {holding ? (
          <>
            <div>
              <dt>Quantity</dt>
              <dd>{holding.quantity}</dd>
            </div>
            <div>
              <dt>Last price</dt>
              <dd>
                {holding.mark.value === null
                  ? "Not recorded"
                  : inr(holding.mark.value)}
              </dd>
            </div>
            <div>
              <dt>Price date</dt>
              <dd>{day(row.as_of)}</dd>
            </div>
            <div>
              <dt>What it cost</dt>
              <dd>
                {holding.basis.value === null
                  ? "Not recorded"
                  : inr(holding.basis.value)}
              </dd>
            </div>
            {holding.unrealized.value !== null && (
              <div>
                <dt>Change since you bought it</dt>
                <dd>{signed(holding.unrealized.value)}</dd>
              </div>
            )}
          </>
        ) : (
          <div>
            <dt>Recorded</dt>
            <dd>{day(row.as_of)}</dd>
          </div>
        )}
      </dl>
      <div className="actions">
        {row.instrument !== CASH && row.value !== null && (
          <button
            type="button"
            className="secondary"
            onClick={() => {
              workspace.preview({
                kind: "price",
                moves: { [row.instrument]: "-10" },
              });
              workspace.go("scenario");
            }}
          >
            Try a 10% fall
          </button>
        )}
        <button
          type="button"
          className="text-button"
          onClick={() => onAsk({ instrument: row.instrument })}
        >
          Ask about it
        </button>
      </div>
    </section>
  );
}

export function Allocation({ state, onAsk }: { state: State; onAsk: Ask }) {
  const { view, instrument } = useStore(workspace);
  // Cash comes last, as it does in Explore.
  const rows = balances(state).sort(
    (a, b) =>
      Number(a.instrument === CASH) - Number(b.instrument === CASH) ||
      Number(b.value ?? -1) - Number(a.value ?? -1),
  );
  const paint = colours(state);
  const total =
    state.portfolio.equity.value ?? state.portfolio.known_subtotal.value;
  const whole = state.portfolio.equity.value !== null;
  const picked = rows.find((row) => row.instrument === instrument);
  const top = Math.max(...rows.map((row) => Number(row.value ?? 0)), 1);
  const pick = (id: string) =>
    workspace.set({ instrument: id === instrument ? null : id });
  const parts = rows.map((row) => ({
    id: row.instrument,
    label: naming(row.instrument, row.name).name,
    size: Number(row.value ?? 0),
    colour: paint(row.instrument),
  }));
  const mix = view === "mix" && whole && Number(total) > 0;

  return (
    <section
      className="allocation"
      aria-labelledby="allocation"
      data-focus="overview.allocation"
    >
      <div className="panel-head">
        <div>
          <h2 id="allocation">Where it sits</h2>
          <p className="muted small">
            {whole
              ? `Shares of ${inr(total)}, cash included`
              : "Shares need every value, so only amounts are shown"}
          </p>
        </div>
        <Segmented
          label="Allocation view"
          options={views}
          value={view}
          onChange={(next) => workspace.set({ view: next })}
        />
      </div>
      <div className="spread" data-view={mix ? "mix" : "list"} key={view}>
        {mix && (
          <>
            <Prism
              scale={Number(total)}
              selected={picked?.instrument}
              onSelect={pick}
              parts={parts}
            />
            {/* With less room, the same shares lie in one strip above the rows. */}
            <Strip
              scale={Number(total)}
              selected={picked?.instrument}
              onSelect={pick}
              parts={parts}
            />
          </>
        )}
        {view === "table" ? (
          <div
            className="table-wrap"
            role="region"
            aria-label="Holdings"
            tabIndex={0}
          >
            <table>
              <thead>
                <tr>
                  <th scope="col">Holding</th>
                  <th scope="col" className="num">
                    Value
                  </th>
                  <th scope="col" className="num">
                    Share
                  </th>
                  <th scope="col" className="num">
                    Recorded
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.instrument} data-entity={row.instrument}>
                    <th scope="row">
                      <button
                        type="button"
                        className="row-button"
                        aria-pressed={row.instrument === instrument}
                        onClick={() => pick(row.instrument)}
                      >
                        <span
                          className="key"
                          style={{ background: paint(row.instrument) }}
                        />
                        <HoldingName id={row.instrument} name={row.name} />
                      </button>
                    </th>
                    <td className="num">{inr(row.value)}</td>
                    <td className="num">
                      {row.share_pct === null
                        ? "Unknown"
                        : percent(row.share_pct)}
                    </td>
                    <td className="num">{day(row.as_of)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <ul className="holdings" data-view={view}>
            {rows.map((row) => (
              <li key={row.instrument} data-entity={row.instrument}>
                <button
                  type="button"
                  aria-pressed={row.instrument === instrument}
                  onClick={() => pick(row.instrument)}
                >
                  <span
                    className="key"
                    style={{ background: paint(row.instrument) }}
                  />
                  <HoldingName id={row.instrument} name={row.name} />
                  <span className="num">
                    <strong>
                      {row.value === null ? "No price" : inr(row.value)}
                    </strong>
                    <small>
                      {row.share_pct === null
                        ? day(row.as_of)
                        : percent(row.share_pct)}
                    </small>
                  </span>
                  {view === "bars" && (
                    <span
                      className="holding-bar"
                      style={{
                        width: `${(Number(row.value ?? 0) / top) * 100}%`,
                        background: paint(row.instrument),
                      }}
                    />
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      {picked && <Inspect state={state} row={picked} onAsk={onAsk} />}
    </section>
  );
}
