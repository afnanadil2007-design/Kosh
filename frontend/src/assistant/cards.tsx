import { useId, useState, type ReactNode } from "react";
import { ArrowUpRight } from "lucide-react";
import type { Card, Preview } from "../app/routes";
import type { WorkspaceResult } from "../app/workspace";
import type { LineReport, StrategyReport } from "../shared/types";
import { HoldingName } from "../ui/Holding";
import { MoveBars } from "../ui/MoveBars";
import { Range } from "../ui/Range";
import { Strip } from "../ui/Strip";
import { colours } from "../ui/holdings";
import {
  day,
  inr,
  inrWhole,
  moved,
  month,
  naming,
  percent,
  percentText,
  signed,
} from "../ui/format";
import { usePriceMove, type PriceMove } from "./usePriceMove";
import { useCardTools } from "./tools";

type Of<K extends Card["kind"]> = Extract<Card, { kind: K }>;

function Frame({
  title,
  tag,
  children,
  note,
  actions,
}: {
  title: ReactNode;
  tag?: { text: string; plan?: boolean };
  children: ReactNode;
  note?: ReactNode;
  actions?: ReactNode;
}) {
  const id = useId();
  return (
    // A group and not a region: a long chat would fill the list of page landmarks.
    <div className="card" role="group" aria-labelledby={id}>
      <header>
        <h4 id={id}>{title}</h4>
        {tag && (
          <span className={`tag${tag.plan ? " plan" : ""}`}>{tag.text}</span>
        )}
      </header>
      {children}
      {(note || actions) && (
        <footer>
          {note && <p className="card-note">{note}</p>}
          {actions && <div className="actions">{actions}</div>}
        </footer>
      )}
    </div>
  );
}

function OpenInExplore({
  inputs,
  label = "Open in Explore",
}: {
  inputs: Preview;
  label?: string;
}) {
  const { explore } = useCardTools();
  return (
    <button
      type="button"
      className="text-button"
      onClick={() => explore(inputs)}
    >
      {label} <ArrowUpRight size={15} aria-hidden="true" />
    </button>
  );
}

const leftOut = (move: PriceMove) =>
  move.unpriced.length > 0
    ? ` ${move.unpriced.length} without a recorded price ${move.unpriced.length > 1 ? "are" : "is"} left out.`
    : "";

/** Two sizes of the same move, side by side on one scale. */
function PriceCases({ cases, live }: { cases: PriceMove[]; live: boolean }) {
  const first = cases[0]!;
  const row = first.rows.find((item) => Number(item.percent) !== 0);
  const { name, code } = naming(row?.instrument ?? "", row?.name ?? "");
  const movesOf = (item: PriceMove) =>
    Object.fromEntries(
      item.rows
        .filter((held) => Number(held.percent) !== 0)
        .map((held) => [held.instrument, held.percent]),
    );
  const single = Object.keys(movesOf(first)).length === 1;
  return (
    <Frame
      title={single ? `Two moves for ${code ?? name}` : "Two price moves"}
      tag={{ text: "What if", plan: true }}
      note={leftOut(first) || undefined}
      actions={
        // Explore holds one what-if at a time, so each case has its own way in.
        live
          ? cases.map((item, index) => {
              const moves = movesOf(item);
              const sizes = [...new Set(Object.values(moves))];
              return (
                <OpenInExplore
                  key={item.id}
                  inputs={{ kind: "price", moves }}
                  label={
                    sizes.length === 1
                      ? `Open ${percent(sizes[0], true)}`
                      : `Open the ${index ? "second" : "first"}`
                  }
                />
              );
            })
          : undefined
      }
    >
      <MoveBars cases={cases} />
    </Frame>
  );
}

function PriceCase({ first, live }: { first: PriceMove; live: boolean }) {
  const { state } = useCardTools();
  const id = useId();
  const [moves, setMoves] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      first.rows
        .filter((row) => Number(row.percent) !== 0)
        .map((row) => [row.instrument, row.percent]),
    ),
  );
  const { result, error, pending } = usePriceMove(moves, first.revision, first);
  const shown = result ?? first;
  const rows = shown.rows.filter((item) => moves[item.instrument]);
  const row = rows[0];
  if (!row) return null;
  const only = rows.length === 1;
  const { name, code } = naming(row.instrument, row.name);
  return (
    <Frame
      title={
        only ? `If ${code ?? name} ${moved(row.percent)}` : "If prices moved"
      }
      tag={{ text: "What if", plan: true }}
      note={
        <>
          {only
            ? `${inr(row.before)} becomes ${inr(row.after)}.`
            : `From prices recorded up to ${day(shown.as_of)}.`}
          {leftOut(shown)}
        </>
      }
      actions={
        live ? <OpenInExplore inputs={{ kind: "price", moves }} /> : undefined
      }
    >
      <div className="card-live" aria-busy={pending}>
        <p className="card-figure">
          <strong>{signed(shown.change)}</strong>
          {shown.change_pct != null && (
            <span>
              {percent(shown.change_pct, true)} of{" "}
              {shown.basis === "portfolio" ? "your total" : "what is priced"}
            </span>
          )}
        </p>
        <MoveBars cases={[shown]} />
        {!only && (
          <details className="figures" open={rows.length < 4}>
            <summary>Each investment</summary>
            <dl className="card-facts">
              {rows.map((item) => (
                <div key={item.instrument}>
                  <dt>
                    <HoldingName id={item.instrument} name={item.name} />
                  </dt>
                  <dd>
                    {inr(item.before)} to {inr(item.after)}
                  </dd>
                </div>
              ))}
            </dl>
          </details>
        )}
      </div>
      {live && only && first.revision === state.setup.revision && (
        <div className="card-slider">
          <label className="sr-only" htmlFor={id}>
            Try another change
          </label>
          <Range
            id={id}
            min={-50}
            max={50}
            step={1}
            origin={0}
            value={Number(moves[row.instrument])}
            aria-valuetext={percent(moves[row.instrument], true)}
            onChange={(event) =>
              setMoves({
                [row.instrument]: percentText(Number(event.target.value)),
              })
            }
          />
          <output className="num" htmlFor={id}>
            {percent(moves[row.instrument], true)}
          </output>
        </div>
      )}
      {error && <p className="card-note">{error}</p>}
    </Frame>
  );
}

/** One made-up portfolio, with a column for each case so they can be compared across. */
function Example({ card }: { card: Of<"example"> }) {
  const first = card.cases[0]!;
  const columns = [
    {
      name: "Now",
      values: first.rows.map((row) => row.before),
      total: first.total_before,
      change: null as string | null,
    },
    ...card.cases.map((item) => ({
      name: `A ${moved(item.percent)}`,
      values: item.rows.map((row) => row.after),
      total: item.total_after,
      change: item.change as string | null,
    })),
  ];
  const scale = Math.max(...columns.map((column) => Number(column.total))) || 1;
  return (
    <Frame title={card.title} tag={{ text: "Made-up numbers", plan: true }}>
      <table className="example">
        <thead>
          <tr>
            <th scope="col">
              <span className="sr-only">Investment</span>
            </th>
            {columns.map((column) => (
              <th key={column.name} scope="col" className="num">
                {column.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {first.rows.map((row, index) => (
            <tr key={row.name}>
              <th scope="row">
                <span className="key" data-part={`slot-${index}`} />
                {row.name}
              </th>
              {columns.map((column) => (
                <td key={column.name} className="num">
                  {inr(column.values[index])}
                </td>
              ))}
            </tr>
          ))}
          <tr className="total">
            <th scope="row">Total</th>
            {columns.map((column) => (
              <td key={column.name} className="num">
                {inr(column.total)}
                {column.change && <small>{signed(column.change)}</small>}
              </td>
            ))}
          </tr>
        </tbody>
      </table>
      <div className="example-bars" aria-hidden="true">
        {columns.map((column) => (
          <span key={column.name} className="move-track">
            {column.values.map((value, index) => (
              <span
                key={index}
                data-part={`slot-${index}`}
                style={{ width: `${(Number(value) / scale) * 100}%` }}
              />
            ))}
          </span>
        ))}
      </div>
    </Frame>
  );
}

/** The same total cut two ways. Names and exact figures are in the table under the strips. */
function Mix({ card }: { card: Of<"mix"> }) {
  const { state } = useCardTools();
  const paint = colours(state);
  const strip = (key: "before" | "after") => (
    <Strip
      scale={Number(card.total)}
      parts={card.rows.map((row) => ({
        id: row.instrument,
        label: naming(row.instrument, row.name).name,
        size: Number(row[key]),
        colour: paint(row.instrument),
      }))}
    />
  );
  return (
    <Frame
      title="A different mix"
      tag={{ text: "What if", plan: true }}
      actions={
        card.revision === state.setup.revision ? (
          <OpenInExplore inputs={{ kind: "mix", weights: card.weights }} />
        ) : undefined
      }
    >
      <div className="compare-strips">
        <span>Now</span>
        {strip("before")}
        <span>What if</span>
        {strip("after")}
      </div>
      <table className="example">
        <thead>
          <tr>
            <th scope="col">
              <span className="sr-only">Holding</span>
            </th>
            <th scope="col" className="num">
              Now
            </th>
            <th scope="col" className="num">
              What if
            </th>
          </tr>
        </thead>
        <tbody>
          {card.rows.map((row) => (
            <tr key={row.instrument}>
              <th scope="row">
                <span
                  className="key"
                  style={{ background: paint(row.instrument) }}
                />
                <HoldingName id={row.instrument} name={row.name} />
              </th>
              <td className="num">
                {inr(row.before)}
                <small>{percent(row.before_pct)}</small>
              </td>
              <td className="num">
                {inr(row.after)}
                <small>{percent(row.after_pct)}</small>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </Frame>
  );
}

function Ranking({ card }: { card: Of<"ranking"> }) {
  const { inspect } = useCardTools();
  const top = Math.max(...card.rows.map((row) => Number(row.value)), 1);
  return (
    <Frame
      title={
        card.order === "largest"
          ? "Investments, largest first"
          : "Investments, smallest first"
      }
      note={
        <>
          {card.cash
            ? `Cash of ${inr(card.cash.value)} is listed separately because it isn’t an investment.`
            : "Cash is not counted here."}
          {!!card.unpriced?.length &&
            ` ${card.unpriced.length} without a recorded price can’t be ranked. Unknown is not zero.`}
        </>
      }
    >
      <ol className="rank">
        {card.rows.map((row) => (
          <li key={row.instrument}>
            <button type="button" onClick={() => inspect(row.instrument)}>
              <HoldingName id={row.instrument} name={row.name} />
              <span className="num">
                {inr(row.value)}
                {row.share_pct && <small>{percent(row.share_pct)}</small>}
              </span>
              <span
                className="rank-bar"
                aria-hidden="true"
                style={{ width: `${(Number(row.value) / top) * 100}%` }}
              />
            </button>
          </li>
        ))}
      </ol>
    </Frame>
  );
}

type Bar = {
  name: string;
  detail?: ReactNode;
  value: string;
  note?: ReactNode;
  size: number;
  /** Jade is what is saved, indigo is what if. Anything else is a grey yardstick. */
  part?: "now" | "after";
};

/** A few values on one scale that starts at zero, with an optional mark to reach. */
function Bars({
  rows,
  mark,
  scale = Math.max(mark ?? 0, ...rows.map((row) => row.size)),
}: {
  rows: Bar[];
  mark?: number;
  scale?: number;
}) {
  const width = (size: number) => `${(size / (scale || 1)) * 100}%`;
  return (
    <div className="bars">
      {rows.map((row) => (
        <div key={row.name}>
          <div className="bar-line">
            <span>
              <strong>{row.name}</strong>
              {row.detail && <small>{row.detail}</small>}
            </span>
            <span className="num">
              <strong>{row.value}</strong>
              {row.note && <small>{row.note}</small>}
            </span>
          </div>
          <span className="move-track" aria-hidden="true">
            <span
              data-part={row.part ?? "other"}
              style={{ width: width(row.size) }}
            />
            {mark !== undefined && (
              <span className="bar-mark" style={{ left: width(mark) }} />
            )}
          </span>
        </div>
      ))}
    </div>
  );
}

function Goal({ card }: { card: Of<"goal_change"> }) {
  const { revise, state } = useCardTools();
  const { saved, proposed, beside } = card;
  const current = card.revision === state.setup.revision;
  const growth = (path: typeof saved) =>
    Number(path.annual_return) === 0
      ? "no growth"
      : `${percent(path.annual_return)} growth a year`;
  // Every row usually rests on the same growth, so the card says it once.
  const paths = [saved, proposed, beside].filter((path) => path != null);
  const shared = new Set(paths.map(growth)).size === 1;
  const detail = (path: typeof saved) =>
    [
      `${inr(path.monthly)} a month to ${month(path.target_date)}`,
      path.start && `${inrWhole(path.start)} saved already`,
      path.skipped &&
        `${path.skipped} ${path.skipped === 1 ? "payment" : "payments"} skipped`,
      !shared && growth(path),
    ]
      .filter(Boolean)
      .join(", ");
  const plain = (path: typeof saved) =>
    !path.start && !path.skipped && !card.target_today;
  const inputs = (path: typeof saved): Preview => ({
    kind: "goal",
    monthly: path.monthly,
    target_date: path.target_date,
    annual_return: path.annual_return,
  });
  const bar = (name: string, path: typeof saved): Bar => ({
    name,
    detail: detail(path),
    value: inrWhole(path.end_value),
    note:
      Number(path.shortfall) === 0
        ? "covers the target"
        : `${inrWhole(path.shortfall)} short`,
    size: Number(path.end_value),
    part: path === saved ? "now" : "after",
  });
  return (
    <Frame
      title={card.title}
      tag={
        proposed || shared
          ? {
              text: [proposed && "what if", shared && growth(saved)]
                .filter(Boolean)
                .join(" · ")
                .replace(/^./, (letter) => letter.toUpperCase()),
              plan: Boolean(proposed),
            }
          : undefined
      }
      actions={
        // Explore and the plan form have no place for a pause or a different starting amount.
        proposed && beside && current && plain(proposed) && plain(beside) ? (
          <>
            <OpenInExplore inputs={inputs(proposed)} label="Open the first" />
            <OpenInExplore inputs={inputs(beside)} label="Open the second" />
          </>
        ) : proposed && !beside && current && plain(proposed) ? (
          <>
            <OpenInExplore inputs={inputs(proposed)} />
            <button
              type="button"
              className="text-button"
              onClick={() =>
                revise({
                  monthly: proposed.monthly,
                  target_date: proposed.target_date,
                  annual_return: proposed.annual_return,
                })
              }
            >
              Review as a new plan
            </button>
          </>
        ) : undefined
      }
    >
      <Bars
        mark={Number(card.target)}
        rows={[
          bar("Saved plan", saved),
          ...(proposed
            ? [bar(beside ? "First way" : "What if", proposed)]
            : []),
          ...(beside ? [bar("Second way", beside)] : []),
        ]}
      />
      {card.target_today && (
        <p className="card-note">
          The line is the target at the prices you’d pay then. It is{" "}
          {inrWhole(card.target_today)} at today’s prices.
        </p>
      )}
    </Frame>
  );
}

const simulated = { text: "Simulation", plan: true };
const measures = {
  result: (line: LineReport) => ({
    value: inrWhole(line.final),
    note: percent(line.return_pct, true),
    size: Number(line.final),
  }),
  costs: (line: LineReport) => ({
    value: inrWhole(line.costs),
    note: `${line.trades} ${line.trades === 1 ? "trade" : "trades"}`,
    size: Number(line.costs),
  }),
  falls: ({ fall }: LineReport) => ({
    value: Number(fall.pct) ? percent(`-${fall.pct}`) : "None",
    note: fall.high && fall.low && `${day(fall.high)} to ${day(fall.low)}`,
    size: Number(fall.pct),
  }),
};

function testBars(
  lines: LineReport[],
  about: keyof typeof measures = "result",
): Bar[] {
  return lines.map((line, index) => ({
    name: line.name,
    ...measures[about](line),
    part: index ? undefined : "after",
  }));
}

function OpenTest({ result, name }: { result: WorkspaceResult; name: string }) {
  const { openTest } = useCardTools();
  return (
    <button
      type="button"
      className="text-button"
      onClick={() => openTest(result)}
    >
      {name} <ArrowUpRight size={15} aria-hidden="true" />
    </button>
  );
}

const conditions = (report: StrategyReport) =>
  `${inr(report.initial)} of pretend money, ${day(report.start)} to ${day(report.end)}${report.synthetic ? ", on made-up prices" : ""}.`;

/** One test: every line on the same dates, measured by the thing the question was about. */
function Test({ card }: { card: Of<"strategy"> }) {
  const { report, about, run, line } = card;
  return (
    <Frame
      title={
        {
          result: "Where each line ended",
          costs: "What trading cost",
          falls: "Largest fall from a peak",
        }[about]
      }
      tag={simulated}
      note={conditions(report)}
      actions={
        <OpenTest
          name="Open in Strategy Studio"
          result={{ run, line, falls: about === "falls" }}
        />
      }
    >
      <Bars rows={testBars(report.lines, about)} />
    </Frame>
  );
}

/** Two tests, each beside simply holding on its own dates, on one scale. */
function TestPair({ card }: { card: Of<"strategy_pair"> }) {
  const pairs = card.reports.map((report) => [
    report.lines[0]!,
    report.lines.at(-1)!,
  ]);
  const scale = Math.max(...pairs.flat().map((line) => Number(line.final)));
  return (
    <Frame title="Two tests, each beside holding" tag={simulated}>
      {card.reports.map((report, index) => (
        <div key={card.runs[index]} className="card-part">
          <Bars rows={testBars(pairs[index]!)} scale={scale} />
          <p className="card-note">{conditions(report)}</p>
          <OpenTest
            name={`Open the ${report.rule.toLowerCase()}`}
            result={{ run: card.runs[index]! }}
          />
        </div>
      ))}
    </Frame>
  );
}

function Features({ card }: { card: Of<"features"> }) {
  const { ask, show } = useCardTools();
  return (
    <ul className="card feature-list">
      {card.items.map((item) => (
        <li key={item.label}>
          <div>
            <strong>{item.label}</strong>
            <p>{item.detail}</p>
          </div>
          {item.element ? (
            <button
              type="button"
              className="chip"
              aria-label={`Show me ${item.label}`}
              onClick={() => show(item.element!)}
            >
              Show me
            </button>
          ) : (
            item.ask && (
              <button
                type="button"
                className="chip"
                onClick={() => ask(item.ask!)}
              >
                Try it
              </button>
            )
          )}
        </li>
      ))}
    </ul>
  );
}

function Summary({ card }: { card: Of<"summary"> }) {
  const { show } = useCardTools();
  return (
    <Frame title={card.complete ? "What you have" : "What Kosh can price"}>
      <p className="card-figure">
        <strong>{inr(card.total)}</strong>
        <span>
          {card.priced_from && card.priced_to
            ? card.priced_from === card.priced_to
              ? `Prices from ${day(card.priced_to)}`
              : `Prices from ${day(card.priced_from)} to ${day(card.priced_to)}`
            : "No recorded prices"}
        </span>
      </p>
      <dl className="card-facts">
        <div>
          <dt>Investments</dt>
          <dd>{inr(card.invested)}</dd>
        </div>
        <div>
          <dt>Cash</dt>
          <dd>{inr(card.cash)}</dd>
        </div>
      </dl>
      {(card.gaps?.length ?? 0) > 0 && (
        <ul className="gap-list">
          {card.gaps!.map((gap) => (
            <li key={gap.label}>
              <span>
                <strong>{gap.label}</strong>
                <small>{gap.detail}</small>
              </span>
              {gap.element && (
                <button
                  type="button"
                  className="chip"
                  aria-label={`Show me where to fix: ${gap.label}`}
                  onClick={() => show(gap.element!)}
                >
                  Show me
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </Frame>
  );
}

function Performance({ card }: { card: Of<"performance"> }) {
  return (
    <Frame title={`${day(card.start)} to ${day(card.end)}`}>
      <p className="card-figure">
        <strong>{percent(card.return_pct, true)}</strong>
        <span>return, with money you moved in or out taken off</span>
      </p>
      <dl className="card-facts">
        <div>
          <dt>Started at</dt>
          <dd>{inr(card.opening)}</dd>
        </div>
        <div>
          <dt>Moved in or out</dt>
          <dd>{signed(card.net_flow)}</dd>
        </div>
        <div>
          <dt>Gain or loss</dt>
          <dd>{signed(card.gain)}</dd>
        </div>
        <div>
          <dt>Ended at</dt>
          <dd>{inr(card.closing)}</dd>
        </div>
      </dl>
    </Frame>
  );
}

function Holding({ card }: { card: Of<"holding"> }) {
  const { inspect } = useCardTools();
  const { holding } = card;
  return (
    <Frame
      title={<HoldingName id={holding.instrument} name={holding.name} />}
      actions={
        <button
          type="button"
          className="text-button"
          onClick={() => inspect(holding.instrument)}
        >
          Open in Overview <ArrowUpRight size={15} aria-hidden="true" />
        </button>
      }
    >
      <p className="card-figure">
        <strong>{inr(holding.value)}</strong>
        {holding.share_pct && (
          <span>{percent(holding.share_pct)} of your portfolio</span>
        )}
      </p>
      <dl className="card-facts">
        <div>
          <dt>Quantity</dt>
          <dd>{card.quantity}</dd>
        </div>
        <div>
          <dt>Last price</dt>
          <dd>
            {card.price == null
              ? "Not recorded"
              : `${inr(card.price)}, ${day(card.price_as_of)}`}
          </dd>
        </div>
      </dl>
    </Frame>
  );
}

/** The complete list of things an answer can draw. Anything else is ignored. */
export function CardView({ card, live }: { card: Card; live: boolean }) {
  switch (card.kind) {
    case "price_move":
      return card.cases.length > 1 ? (
        <PriceCases cases={card.cases} live={live} />
      ) : (
        <PriceCase first={card.cases[0]!} live={live} />
      );
    case "mix":
      return <Mix card={card} />;
    case "example":
      return <Example card={card} />;
    case "ranking":
      return <Ranking card={card} />;
    case "goal_change":
      return <Goal card={card} />;
    case "features":
      return <Features card={card} />;
    case "summary":
      return <Summary card={card} />;
    case "performance":
      return <Performance card={card} />;
    case "holding":
      return <Holding card={card} />;
    case "strategy":
      return <Test card={card} />;
    case "strategy_pair":
      return <TestPair card={card} />;
    default:
      return null;
  }
}
