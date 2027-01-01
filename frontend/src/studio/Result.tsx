import type { Ref } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { workspace, type WorkspaceResult } from "../app/workspace";
import type { Ask } from "../overview/Overview";
import type { LineReport, Run, Segment, State } from "../shared/types";
import { day, inr, inrWhole, naming, percent } from "../ui/format";
import { PathChart } from "../ui/PathChart";
import { Segmented } from "../ui/Segmented";
import type { LineId, Shown } from "./screen";

type Fill = Record<
  "date" | "instrument" | "side" | "quantity" | "fill_price",
  string
> & { commission?: string; slippage?: string };

const segmentOf = ({ result }: Run, line: LineId): Segment =>
  line === "baseline" ? result!.baseline : result!.families[line]!;
const fillsOf = (segment: Segment) => segment.fills as unknown as Fill[];
const pointOf = (segment: Segment, date: string) =>
  segment.curve.find((item) => item.date === date) ?? segment.curve.at(-1)!;
const verb = (fill: Fill) => (fill.side === "sale" ? "Sold" : "Bought");

function headline(line: LineReport, holding: LineReport) {
  if (line === holding) return "Simply holding, on the same dates";
  if (!line.trades) return "This rule never bought anything";
  const gap = Number(line.final) - Number(holding.final);
  return gap === 0
    ? "Ended level with simply holding"
    : `Ended ${gap > 0 ? "ahead of" : "behind"} simply holding`;
}

const holdingName = (state: State) => (id: string) =>
  naming(
    id,
    state.portfolio.holdings.find((item) => item.instrument === id)?.name ?? id,
  ).name;

const show = (shown: Shown, next: Partial<WorkspaceResult>) =>
  workspace.set({
    result: {
      run: shown.run,
      line: shown.line.line,
      date: shown.date,
      falls: shown.falls,
      ...next,
    },
  });

/** What was traded and held on one day, and what the rule decided for the next one. */
export function OneDay({
  state,
  shown,
  record,
}: {
  state: State;
  shown: Shown;
  record: Run;
}) {
  const segment = segmentOf(record, shown.line.line);
  const point = pointOf(segment, shown.date);
  const nameOf = holdingName(state);
  const pick = (date: string) => show(shown, { date });
  const fills = fillsOf(segment);
  const today = fills.filter((fill) => fill.date === point.date);
  const before = fills.filter((fill) => fill.date < point.date).at(-1)?.date;
  const after = fills.find((fill) => fill.date > point.date)?.date;
  const held = Object.entries(point.positions ?? {}).filter(
    ([, units]) => Number(units) > 0,
  );
  const next = Object.entries(point.next_orders ?? {});
  return (
    <section className="panel stack" aria-labelledby="one-day">
      <div className="panel-head">
        <h2 id="one-day">{day(point.date)}</h2>
        <div className="actions">
          <button
            type="button"
            className="icon-button"
            aria-label="Previous trade"
            disabled={!before}
            onClick={() => before && pick(before)}
          >
            <ChevronLeft size={18} aria-hidden="true" />
          </button>
          <button
            type="button"
            className="icon-button"
            aria-label="Next trade"
            disabled={!after}
            onClick={() => after && pick(after)}
          >
            <ChevronRight size={18} aria-hidden="true" />
          </button>
        </div>
      </div>
      <dl className="facts">
        <div>
          <dt>Worth at the close</dt>
          <dd>{inr(point.equity)}</dd>
        </div>
        <div>
          <dt>Of that, cash</dt>
          <dd>{inr(point.cash)}</dd>
        </div>
        {held.map(([id, units]) => (
          <div key={id}>
            <dt>{nameOf(id)}</dt>
            <dd>{units} units</dd>
          </div>
        ))}
      </dl>
      <ul className="rows trades-today">
        {today.map((fill, index) => (
          <li key={index}>
            {verb(fill)} {fill.quantity} units of {nameOf(fill.instrument)} at{" "}
            {inr(fill.fill_price)}, with a {inr(fill.commission)} fee.
          </li>
        ))}
        {!today.length && <li className="muted">No trade on this day.</li>}
        {next.map(([id, units]) => (
          <li key={id} className="muted">
            {Number(units) === 0
              ? `At the close the rule said to sell all of ${nameOf(id)} the next day.`
              : `At the close the rule said to hold up to ${units} units of ${nameOf(id)} the next day.`}
          </li>
        ))}
      </ul>
      {fills.length > 0 && (
        <details className="more">
          <summary>All {fills.length} simulated trades</summary>
          <div
            className="table-wrap tall"
            role="region"
            aria-label="Simulated trades"
            tabIndex={0}
          >
            <table>
              <thead>
                <tr>
                  <th scope="col">Day</th>
                  <th scope="col">Trade</th>
                  <th scope="col" className="num">
                    Units
                  </th>
                  <th scope="col" className="num">
                    Price
                  </th>
                  <th scope="col" className="num">
                    Fee
                  </th>
                  <th scope="col" className="num">
                    Price gap
                  </th>
                </tr>
              </thead>
              <tbody>
                {fills.map((fill, index) => (
                  <tr key={index}>
                    <th scope="row">
                      <button
                        type="button"
                        className="row-button"
                        aria-pressed={fill.date === point.date}
                        onClick={() => pick(fill.date)}
                      >
                        {day(fill.date)}
                      </button>
                    </th>
                    <td>
                      {verb(fill)} {nameOf(fill.instrument)}
                    </td>
                    <td className="num">{fill.quantity}</td>
                    <td className="num">{inr(fill.fill_price)}</td>
                    <td className="num">{inr(fill.commission)}</td>
                    <td className="num">{inr(fill.slippage)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
    </section>
  );
}

/** The exact record behind a result, for anyone who wants to check or repeat it. */
function HowItRan({ record, line }: { record: Run; line: LineId }) {
  const { dataset, evidence_quality: evidence, result_hash } = record.result!;
  const segment = segmentOf(record, line);
  const facts: [string, unknown][] = [
    ["Days replayed", evidence?.coverage.valued_sessions],
    [
      "Earlier days needed",
      evidence &&
        `${evidence.warmup.required_sessions} of ${evidence.warmup.available_sessions}`,
    ],
    [
      "Money invested on an average day",
      segment.mean_exposure_pct && percent(segment.mean_exposure_pct),
    ],
    [
      "Bought and sold, against average value",
      segment.turnover_pct && percent(segment.turnover_pct),
    ],
    ["Prices", `${String(dataset.id)}, ${String(dataset.revision)}`],
    ["Calendar", dataset.calendar],
    ["Licence", dataset.license],
    ["Test", record.id],
    ["Result hash", result_hash],
  ];
  return (
    <details className="more">
      <summary>How it was run</summary>
      <div className="stack">
        <ul className="plain-list">
          <li>
            A rule is checked at each day’s close and traded at the next day’s
            open. Every line starts with the same money on the same dates.
          </li>
          <li>
            Whole units only, no borrowing and no short selling. A missing price
            stops the test instead of being filled in.
          </li>
        </ul>
        <dl className="facts small-facts">
          {facts
            .filter(([, value]) => value !== undefined)
            .map(([name, value]) => (
              <div key={name}>
                <dt>{name}</dt>
                <dd>{String(value)}</dd>
              </div>
            ))}
        </dl>
      </div>
    </details>
  );
}

/** What one test can and cannot tell you. */
function Limits({ shown, record }: { shown: Shown; record?: Run }) {
  const { line, report } = shown;
  return (
    <section className="panel stack" aria-labelledby="limits">
      <h2 id="limits">What this can’t tell you</h2>
      <ul className="plain-list">
        <li>
          Whether the rule will work in future. This is one replay of one set of
          prices, and Kosh has no separate market history to check it against.
        </li>
        <li>
          What you would really keep. Taxes, settlement and the effect of your
          own trades on the price are left out.
        </li>
        {report.costlier_fee_pct && report.costlier_gap_pct && (
          <li>
            What trading would cost you.{" "}
            {line.costlier_final
              ? `With a ${percent(report.costlier_fee_pct)} fee and a ${percent(report.costlier_gap_pct)} price gap it would have ended at ${inr(line.costlier_final)}.`
              : "With higher costs this test could not finish."}
          </li>
        )}
        <li>
          How much you could lose. Kosh shows no risk forecast, because its
          estimator has only been tried on made-up prices and isn’t calibrated.
        </li>
      </ul>
      {record && <HowItRan record={record} line={line.line} />}
    </section>
  );
}

function Lines({ shown }: { shown: Shown }) {
  const { report } = shown;
  const checked = report.lines.some((item) => item.check_return_pct);
  return (
    <div
      className="table-wrap"
      role="region"
      aria-label="Every line, same dates, money and costs"
      tabIndex={0}
    >
      <table className="lines">
        <caption>
          Same dates, money and costs. Pick a line to see it in the chart.
        </caption>
        <thead>
          <tr>
            <th scope="col">Line</th>
            <th scope="col" className="num">
              Ended at
            </th>
            <th scope="col" className="num">
              Return
            </th>
            {checked && (
              <th scope="col" className="num">
                Final check
              </th>
            )}
            <th scope="col" className="num">
              Largest fall
            </th>
            <th scope="col" className="num">
              Costs
            </th>
          </tr>
        </thead>
        <tbody>
          {report.lines.map((item) => (
            <tr key={item.line} data-on={item === shown.line}>
              <th scope="row">
                <button
                  type="button"
                  className="row-button"
                  aria-pressed={item === shown.line}
                  onClick={() => show(shown, { line: item.line })}
                >
                  {item.name}
                </button>
              </th>
              <td className="num">{inr(item.final)}</td>
              <td className="num">{percent(item.return_pct, true)}</td>
              {checked && (
                <td className="num">
                  {item.check_return_pct
                    ? percent(item.check_return_pct, true)
                    : "Not worked out"}
                </td>
              )}
              <td className="num">
                {Number(item.fall.pct) ? percent(`-${item.fall.pct}`) : "None"}
              </td>
              <td className="num">{inr(item.costs)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function Result({
  shown,
  record,
  problem,
  heading,
  onAsk,
}: {
  shown: Shown;
  /** The full record, once it has loaded. Everything else on the page comes from the report. */
  record?: Run;
  problem?: { text: string; retry: () => void };
  heading: Ref<HTMLHeadingElement>;
  onAsk: Ask;
}) {
  const { run, report, line, date, falls } = shown;
  const holding = report.lines.at(-1)!;
  const compared = line === holding ? null : holding;
  const segment = record && segmentOf(record, line.line);
  const path = (from: Segment) =>
    from.curve.map((item) => ({
      date: item.date,
      scenario: falls ? `-${item.drawdown_pct}` : item.equity,
    }));
  const hand = (route: "paper" | "journal") => {
    workspace.set({ handoff: { run, line: line.line } });
    workspace.go(route);
  };

  return (
    <div className="stack results">
      <section className="panel stack" aria-labelledby="test-result">
        <div className="panel-head">
          <h2 id="test-result" ref={heading} tabIndex={-1}>
            {headline(line, holding)}
          </h2>
          <span className="tag plan">Simulation</span>
        </div>
        <div className="versus">
          <p>
            <span>{line.name}</span>
            <strong className="hero">{inrWhole(line.final)}</strong>
            <span>
              {percent(line.return_pct, true)} on {inrWhole(report.initial)}
            </span>
          </p>
          {compared && (
            <p>
              <span>{compared.name}</span>
              <strong>{inrWhole(compared.final)}</strong>
              <span>{percent(compared.return_pct, true)}</span>
            </p>
          )}
        </div>
        <p className={report.synthetic ? "notice care" : "notice"}>
          {report.synthetic
            ? "These prices are made up. They climb slowly and swing in a steady pattern, which suits rules that follow trends. A win here says nothing about real markets."
            : "Past prices only. They can’t show what the rule would do next."}
        </p>
        <div className="panel-head">
          {line.fall.low && (
            <Segmented
              label="What the chart shows"
              value={falls ? "falls" : "value"}
              options={[
                ["value", "Value"],
                ["falls", "Fall from peak"],
              ]}
              onChange={(next) => show(shown, { falls: next === "falls" })}
            />
          )}
          <button
            type="button"
            className="text-button"
            onClick={() =>
              onAsk(
                {},
                falls
                  ? "Explain the drawdown at this point."
                  : "Walk me through this result.",
              )
            }
          >
            Ask about this
          </button>
        </div>
        {segment ? (
          <div data-focus="lab.result" data-run={run}>
            <PathChart
              key={run + line.line + String(falls)}
              title={
                falls
                  ? "Fall from the highest point so far"
                  : "Value of the pretend account"
              }
              unit={falls ? "%" : "INR"}
              tone="plan"
              against="neutral"
              selectedDate={pointOf(segment, date).date}
              boundaryDate={report.check_from ?? undefined}
              fillDates={
                falls ? undefined : fillsOf(segment).map((fill) => fill.date)
              }
              points={path(segment)}
              comparison={
                compared ? path(segmentOf(record, compared.line)) : []
              }
              primaryLabel={line.name}
              comparisonLabel={holding.name}
              onSelect={(picked) => show(shown, { date: picked })}
            />
          </div>
        ) : problem ? (
          <div className="notice error" role="alert">
            <p>{problem.text}</p>
            <button
              type="button"
              className="text-button"
              onClick={problem.retry}
            >
              Try again
            </button>
          </div>
        ) : (
          <div role="status">
            <span className="sr-only">Loading the chart…</span>
            <span className="skeleton" style={{ height: 300 }} />
          </div>
        )}
        <Lines shown={shown} />
        <p className="small quiet">
          Costs are a {percent(report.fee_pct)} fee and a{" "}
          {percent(report.gap_pct)} price gap on each trade, already taken off.
          {report.check_from &&
            ` The final check is ${day(report.check_from)} onwards, on its own.`}
        </p>
        <div className="actions">
          <button
            type="button"
            className="secondary"
            onClick={() => hand("paper")}
          >
            Practise it with pretend money
          </button>
          <button
            type="button"
            className="secondary"
            onClick={() => hand("journal")}
          >
            Write it in your Journal
          </button>
        </div>
      </section>
      <Limits shown={shown} record={record} />
    </div>
  );
}
