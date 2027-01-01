import { useState } from "react";
import { MoneyBox } from "../ui/MoneyBox";
import { RotateCcw } from "lucide-react";
import type { Preview } from "../app/routes";
import { useLatest } from "../app/useLatest";
import { preview, request } from "../shared/api";
import type { PageContext, Plan, State } from "../shared/types";
import { Field, TaskForm } from "../shared/controls";
import { PathChart } from "../ui/PathChart";
import { Range } from "../ui/Range";
import { day, inr, inrWhole, percent, signed } from "../ui/format";

type Goal = Extract<Preview, { kind: "goal" }>;

export function GoalMode({
  state,
  inputs,
  onChange,
  refresh,
  onAsk,
  onRevise,
}: {
  state: State;
  inputs: Goal | null;
  onChange: (inputs: Goal | null) => void;
  refresh: () => Promise<void>;
  onAsk: (context: PageContext, question?: string) => void;
  onRevise: (plan: Plan) => void;
}) {
  const [point, setPoint] = useState("");
  const saved: Goal = {
    kind: "goal",
    monthly: state.plan.monthly,
    target_date: state.plan.target_date,
    annual_return: state.plan.annual_return,
  };
  const shown = inputs ?? saved;
  const plan: Plan = {
    ...state.plan,
    monthly: shown.monthly || "0",
    target_date: shown.target_date,
    annual_return: shown.annual_return || "0",
  };
  const { result, error, current, pending, retry } = useLatest(
    state.active_goal
      ? JSON.stringify([state.setup.revision, state.as_of, plan])
      : null,
    (signal) => preview(plan, {}, signal, "goal", true, state.setup.revision),
  );
  const change = (next: Partial<Goal>) => {
    const value = { ...shown, ...next };
    onChange(JSON.stringify(value) === JSON.stringify(saved) ? null : value);
  };

  if (!state.active_goal)
    return (
      <section className="panel empty" data-focus="explore.goal">
        <h2>Set a goal to see its path</h2>
        <p>
          A path needs a target, a date and what you plan to add each month.
        </p>
        <button
          type="button"
          className="primary"
          onClick={() => onRevise(state.plan)}
        >
          Set a goal
        </button>
      </section>
    );
  const end = result?.calculation?.scenario_value;
  const unavailable =
    result && end == null
      ? result.state === "deadline_reached"
        ? "Choose a date in the future."
        : "Kosh needs a price for every holding assigned to this goal."
      : "";
  const ready = current && end != null;
  const covered = result?.gap != null && Number(result.gap) === 0;
  return (
    <div className="split" data-focus="explore.goal">
      <section className="panel stack" aria-labelledby="goal-result">
        <div className="panel-head">
          <h2 id="goal-result">{state.active_goal.title}</h2>
          <span className={`tag${inputs ? " plan" : ""}`}>
            {inputs ? "Nothing is saved" : "Saved plan"}
          </span>
        </div>
        {unavailable || error ? (
          <div className="notice error" role="alert">
            <p>
              {[error || unavailable, ...(result?.warnings ?? [])].join(" ")}
            </p>
            {error && (
              <button type="button" className="text-button" onClick={retry}>
                Try again
              </button>
            )}
          </div>
        ) : (
          <>
            <div className="outcome" aria-busy={pending} aria-live="polite">
              <strong className="hero">{inrWhole(end)}</strong>
              <p>
                by {day(result?.target_date ?? plan.target_date)}
                {result?.gap != null && (
                  <>
                    ,{" "}
                    <strong data-direction={covered ? "up" : "down"}>
                      {covered
                        ? "which covers the target"
                        : `${inrWhole(result.gap)} short`}
                    </strong>
                  </>
                )}
              </p>
            </div>
            {result && (
              <PathChart
                points={result.points}
                target={plan.target}
                title={inputs ? "What-if path" : "Saved path"}
                comparison={inputs ? result.saved_path : []}
                comparisonLabel="Saved plan"
                primaryLabel={inputs ? "What if" : "Saved plan"}
                against="neutral"
                selectedDate={point}
                onSelect={setPoint}
              />
            )}
            {inputs && result?.saved_delta != null && (
              <dl className="facts">
                <div>
                  <dt>Compared with the saved plan</dt>
                  <dd>{signed(result.saved_delta)}</dd>
                </div>
                <div>
                  <dt>Saved plan ends</dt>
                  <dd>
                    {result.saved_gap != null && Number(result.saved_gap) === 0
                      ? "on target"
                      : `${inrWhole(result.saved_gap)} short`}
                  </dd>
                </div>
              </dl>
            )}
          </>
        )}
        <details className="more">
          <summary>How this is worked out</summary>
          <p className="muted small">
            Kosh starts from {inr(result?.current)} assigned to this goal
            {Number(state.plan.cash) > 0 &&
              ` (${inr(state.plan.cash)} of it cash)`}
            . Each full month adds growth at the rate you chose, then your
            contribution. Tax and inflation are not included, and a rate you
            choose is an assumption, not a forecast.
          </p>
        </details>
      </section>
      <section className="panel stack controls" aria-labelledby="goal-controls">
        <div className="panel-head">
          <h2 id="goal-controls">Your assumptions</h2>
          <button
            type="button"
            className="text-button"
            disabled={!inputs}
            onClick={() => onChange(null)}
          >
            <RotateCcw size={15} aria-hidden="true" /> Reset
          </button>
        </div>
        <Field label="Added each month">
          {(props) => (
            <>
              <MoneyBox
                {...props}
                value={shown.monthly}
                onValue={(typed) =>
                  change({ monthly: typed.replace(/[^\d.]/g, "") })
                }
              />
              <Range
                aria-label="Added each month"
                min={0}
                max={Math.max(50_000, Number(state.plan.monthly) * 2)}
                step={500}
                value={Number(shown.monthly) || 0}
                aria-valuetext={inr(shown.monthly || "0")}
                onChange={(event) => change({ monthly: event.target.value })}
              />
            </>
          )}
        </Field>
        <Field label="Needed by">
          {(props) => (
            <input
              {...props}
              type="date"
              required
              value={shown.target_date}
              onChange={(event) =>
                event.target.value &&
                change({ target_date: event.target.value })
              }
            />
          )}
        </Field>
        <Field
          label="Growth a year"
          hint="At 0% the path only adds up what you put in."
        >
          {(props) => (
            <>
              <span className="unit-input">
                <input
                  {...props}
                  inputMode="decimal"
                  value={shown.annual_return}
                  onChange={(event) =>
                    change({
                      annual_return: event.target.value.replace(/[^\d.-]/g, ""),
                    })
                  }
                />
                <span aria-hidden="true">%</span>
              </span>
              <Range
                aria-label="Growth a year"
                origin={0}
                min={-10}
                max={15}
                step={0.5}
                value={Number(shown.annual_return) || 0}
                aria-valuetext={percent(shown.annual_return || "0")}
                onChange={(event) =>
                  change({ annual_return: event.target.value })
                }
              />
            </>
          )}
        </Field>
        {inputs && ready && (
          <div className="stack-s">
            <button
              type="button"
              className="primary"
              onClick={() => onRevise(plan)}
            >
              Review as a new plan
            </button>
            <TaskForm
              secondary
              submit="Save this what-if"
              onSubmit={async () => {
                await request("/scenarios", {
                  plan,
                  kind: "goal",
                  weights: {},
                  name: "Different goal path",
                  base_revision: state.setup.revision,
                });
                await refresh();
              }}
            />
          </div>
        )}
        {ready && (
          <button
            type="button"
            className="text-button"
            onClick={() => onAsk({}, "Why does this path end where it does?")}
          >
            Ask about this path
          </button>
        )}
      </section>
    </div>
  );
}
