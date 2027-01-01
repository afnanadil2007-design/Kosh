import { useRef, useState } from "react";
import { ArrowRight } from "lucide-react";
import { useStore } from "../app/store";
import { workspace, type TestDraft } from "../app/workspace";
import { request, sameRequest } from "../shared/api";
import type { Run, State, StrategyReport } from "../shared/types";
import { Choices, Field, MoneyInput } from "../shared/controls";
import { day, inr, naming } from "../ui/format";
import { Segmented } from "../ui/Segmented";
import { Days } from "../ui/text";
import { RuleForm } from "./RuleForm";
import {
  findRule,
  planTest,
  usualDates,
  usualSplit,
  type Prices,
  type Rule,
  type RuleVersion,
} from "./runs";

const pricesName = (prices: Prices) =>
  prices.synthetic
    ? "Made-up sample prices"
    : `${prices.source_id ?? prices.id} (${prices.revision})`;

function Percent({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <Field label={label}>
      {(props) => (
        <span className="unit-input">
          <input
            {...props}
            inputMode="decimal"
            value={value}
            onChange={(event) => onChange(event.target.value)}
          />
          <span aria-hidden="true">%</span>
        </span>
      )}
    </Field>
  );
}

/** What a finished test used, in the words the form uses. */
export function Tested({
  report,
  onChange,
}: {
  report: StrategyReport;
  onChange: () => void;
}) {
  return (
    <section className="panel stack-s" aria-labelledby="tested">
      <h2 id="tested">What was tested</h2>
      <p>
        <strong>{report.rule}.</strong>{" "}
        <span className="muted">
          <Days>{report.plain}</Days>
        </span>
      </p>
      <p className="small quiet">
        {report.synthetic ? "Made-up sample prices" : `${report.prices} prices`}
        , {day(report.start)} to {day(report.end)}, starting with{" "}
        {inr(report.initial)} of pretend money.
      </p>
      <button type="button" className="secondary" onClick={onChange}>
        Change the test
      </button>
    </section>
  );
}

/** Everything one test needs. The draft lives in the workspace, so leaving the page keeps it. */
export function Setup({
  state,
  rules,
  prices,
  onRule,
  onRun,
  onCancel,
}: {
  state: State;
  rules: Rule[];
  prices: Prices[];
  onRule: (version: RuleVersion) => void;
  onRun: (run: Run) => Promise<void>;
  /** Given when a finished test is on screen to go back to. */
  onCancel?: () => void;
}) {
  const { test } = useStore(workspace);
  const change = (next: Partial<TestDraft>) =>
    workspace.set({ test: { ...test, ...next } });
  const writing = useRef<HTMLDetailsElement>(null);
  const [attempt] = useState(sameRequest);
  const [approval] = useState(sameRequest);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");

  const held = state.portfolio.holdings.map((item) => item.instrument);
  const set = prices.find((item) => item.id === test.prices) ?? prices[0];
  const rule = findRule(rules, test.rule) ?? rules[0];
  const plan = planTest(test, rule, set, held);
  const dates = test.dates ?? (set && rule ? usualDates(set, rule) : null);
  const split = test.split ?? (set ? usualSplit(set, held) : {});
  const uncovered = held.filter((id) => !set?.instruments.includes(id));
  const nameOf = (id: string) =>
    naming(
      id,
      state.portfolio.holdings.find((item) => item.instrument === id)?.name ??
        id,
    ).name;

  /** A ready-made rule is confirmed by running it, because its exact wording is on screen. */
  async function confirmed(chosen: Rule) {
    if (chosen.version) return chosen.version;
    const saved = await request<{ id: string }>("/strategies/approve", {
      name: chosen.name,
      definition: chosen.definition,
      request_id: approval.identify(chosen.key),
    });
    return saved.id;
  }

  async function run() {
    if (plan.problem !== null || !rule) return;
    setRunning(true);
    setError("");
    try {
      const payload = { ...plan.payload, strategy_id: await confirmed(rule) };
      const result = await request<Run>("/experiments", {
        ...payload,
        request_id: attempt.identify(payload),
      });
      attempt.done();
      await onRun(result);
      if (result.status !== "completed")
        setError(result.error ?? "The test ended without a result.");
    } catch (cause) {
      setError((cause as Error).message);
    } finally {
      setRunning(false);
    }
  }

  return (
    <section
      className="panel stack setup-test"
      aria-labelledby="set-up"
      data-focus="lab.compare"
    >
      <div className="panel-head">
        <h2 id="set-up">{onCancel ? "Change the test" : "Set up a test"}</h2>
        {onCancel && (
          <button
            type="button"
            className="text-button muted"
            onClick={onCancel}
          >
            Cancel
          </button>
        )}
      </div>
      <div data-field="rule">
        <Choices
          legend="Rule"
          value={rule?.key ?? ""}
          options={rules.map((item) => [
            item.key,
            item.name,
            <Days key={item.key}>{item.plain}</Days>,
          ])}
          onChange={(key) => change({ rule: key })}
        />
      </div>
      <details className="more" data-focus="lab.rules" ref={writing}>
        <summary>Write your own rule</summary>
        <RuleForm
          onConfirm={(version) => {
            onRule(version);
            change({ rule: version.id });
            if (writing.current) writing.current.open = false;
          }}
        />
      </details>
      {set && (
        <>
          <div className="pair wide">
            <Field label="Prices">
              {(props) => (
                <select
                  {...props}
                  value={set.id}
                  onChange={(event) =>
                    change({
                      prices: event.target.value,
                      dates: null,
                      split: null,
                    })
                  }
                >
                  {prices.map((item) => (
                    <option key={item.id} value={item.id}>
                      {pricesName(item)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
            <div data-field="money">
              <MoneyInput
                label="Pretend money to start with"
                hint=""
                value={test.money}
                onChange={(money) => change({ money })}
              />
            </div>
          </div>
          <details className="more">
            <summary>Dates, split and costs</summary>
            <div className="stack">
              <div className="pair">
                {(
                  [
                    ["start", "From"],
                    ["end", "To"],
                  ] as const
                ).map(([key, name]) => (
                  <Field key={key} label={name}>
                    {(props) => (
                      <input
                        {...props}
                        type="date"
                        min={set.sessions[0]}
                        max={set.sessions.at(-1)}
                        value={dates?.[key] ?? ""}
                        onChange={(event) =>
                          dates &&
                          event.target.value &&
                          change({
                            dates: { ...dates, [key]: event.target.value },
                          })
                        }
                      />
                    )}
                  </Field>
                ))}
              </div>
              <Field
                label="Final check from"
                hint="Days kept apart from the rest, so you can see whether a rule still holds up. Clear it to leave this out."
              >
                {(props) => (
                  <input
                    {...props}
                    type="date"
                    min={dates?.start}
                    max={dates?.end}
                    value={dates?.check ?? ""}
                    onChange={(event) =>
                      dates &&
                      change({
                        dates: { ...dates, check: event.target.value },
                      })
                    }
                  />
                )}
              </Field>
              {Object.keys(split).map((id) => (
                <Percent
                  key={id}
                  label={`Share in ${nameOf(id)}`}
                  value={split[id]!}
                  onChange={(value) =>
                    change({ split: { ...split, [id]: value } })
                  }
                />
              ))}
              {uncovered.length > 0 && (
                <p className="small quiet">
                  These prices don’t include {uncovered.map(nameOf).join(", ")}.
                </p>
              )}
              <div className="pair">
                <div data-field="fee">
                  <Percent
                    label="Fee per trade"
                    value={test.fee}
                    onChange={(fee) => change({ fee })}
                  />
                </div>
                <div data-field="gap">
                  <Percent
                    label="Price gap"
                    value={test.gap}
                    onChange={(gap) => change({ gap })}
                  />
                </div>
              </div>
              <p className="small quiet">
                The price gap is how much worse than the quoted price a trade
                goes through.
              </p>
              <div className="stack-s" data-field="cadence">
                <p className="label">Rebalancing line</p>
                <Segmented
                  label="Rebalancing line"
                  value={test.cadence}
                  options={[
                    ["monthly", "Every month"],
                    ["quarterly", "Every quarter"],
                  ]}
                  onChange={(cadence) => change({ cadence })}
                />
              </div>
              {(test.dates || test.split) && (
                <button
                  type="button"
                  className="text-button muted"
                  onClick={() => change({ dates: null, split: null })}
                >
                  Use the usual dates and split
                </button>
              )}
            </div>
          </details>
        </>
      )}
      {/* Without any prices the page has already said what to do first. */}
      {!set ? null : plan.problem === null ? (
        <p className="small quiet">
          Replays {plan.days} days, {day(plan.start)} to {day(plan.end)}
          {plan.checked > 0 && `. The last ${plan.checked} are a final check`}.
        </p>
      ) : (
        <p className="notice">{plan.problem}</p>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      {set && (
        <button
          type="button"
          className="primary"
          disabled={running || plan.problem !== null}
          aria-busy={running}
          onClick={() => void run()}
        >
          {running ? "Replaying the prices…" : "Run the comparison"}
          {!running && <ArrowRight size={17} aria-hidden="true" />}
        </button>
      )}
    </section>
  );
}
