import { useRef, useState, type ReactNode } from "react";
import { MoneyBox } from "../ui/MoneyBox";
import { useLatest } from "../app/useLatest";
import { preview, request, sameRequest } from "../shared/api";
import type { Plan, Preview, Profile, Setup, State } from "../shared/types";
import { Field, Notice, TaskForm } from "../shared/controls";
import { day, inr, inrWhole, percent } from "../ui/format";
import { PathChart } from "../ui/PathChart";
import { Changes } from "./Changes";
import { Counted } from "./Counted";
import { amount, changes, laterBy, problems, unitsProblem } from "./plan";
import "./goal.css";

function Shortcuts({
  options,
  onPick,
}: {
  options: [string, string][];
  onPick: (value: string) => void;
}) {
  return (
    <div className="shortcuts">
      {options.map(([name, value]) => (
        <button key={name} type="button" onClick={() => onPick(value)}>
          {name}
        </button>
      ))}
    </div>
  );
}

function Outcome({ plan, result }: { plan: Plan; result: Preview }) {
  const end = result.calculation?.scenario_value;
  if (end == null)
    return (
      <Notice error>
        <p>
          {result.warnings.join(" ") ||
            "Kosh needs a price for everything counted towards this goal."}
        </p>
      </Notice>
    );
  const short = Number(result.gap ?? 0) > 0;
  return (
    <>
      <div className="outcome">
        <strong className="hero">{inrWhole(end)}</strong>
        <p>
          by {day(plan.target_date)},{" "}
          <strong data-direction={short ? "down" : "up"}>
            {short
              ? `${inrWhole(result.gap)} short of ${inrWhole(plan.target)}`
              : `which covers ${inrWhole(plan.target)}`}
          </strong>
        </p>
      </div>
      <PathChart
        points={result.points}
        target={plan.target}
        title="How it gets there"
        primaryLabel="This plan"
      />
      <p className="muted small">
        It starts from {inr(result.current)} and adds{" "}
        {Number(plan.monthly)
          ? `${inr(plan.monthly)} at the end of each month`
          : "nothing"}
        ,{" "}
        {Number(plan.annual_return)
          ? `with ${percent(plan.annual_return)} growth a year. That rate is your assumption, not a forecast.`
          : "with no growth. Real prices rise and fall."}{" "}
        Tax and inflation aren’t included.
      </p>
    </>
  );
}

/**
 * Sets a goal, or changes the one in use. The result follows every edit, and nothing is saved
 * until the person has seen what changes and confirmed it.
 */
export function GoalForm({
  state,
  profile,
  plan,
  onChange,
  beforeSaving,
  onSaved,
  beside,
}: {
  state: State;
  profile: Profile;
  plan: Plan;
  onChange: (plan: Plan) => void;
  /** Setup saves its own answers first, so that the goal is approved with them. */
  beforeSaving?: () => Promise<Setup>;
  onSaved: () => Promise<void>;
  /** A second choice next to the main button. */
  beside?: ReactNode;
}) {
  const [accepted, setAccepted] = useState("");
  const [tried, setTried] = useState(false);
  const [approval] = useState(sameRequest);
  const form = useRef<HTMLDivElement>(null);
  const goal = state.active_goal;
  const edit = (change: Partial<Plan>) => onChange({ ...plan, ...change });

  const wrong = problems(plan, state);
  const invalid =
    Object.values(wrong).some(Boolean) ||
    state.portfolio.holdings.some(({ instrument: id, quantity }) =>
      unitsProblem(plan.assignments[id] ?? "0", quantity),
    );
  const { result, error, pending, current } = useLatest(
    invalid ? null : JSON.stringify([state.setup.revision, plan]),
    (signal) => preview(plan, {}, signal),
  );
  // Accepting old prices covers the ones named at the time, not others picked later.
  const old = (result?.current != null && result.warnings.join(" ")) || "";
  const differences = goal && changes(state, goal, plan);
  const counted =
    Number(plan.cash) > 0 || Object.values(plan.assignments).some(Number);
  // An empty field is only called wrong after someone has tried to go on without it.
  const say = (key: keyof typeof wrong) =>
    tried || plan[key] ? wrong[key] : undefined;

  return (
    <div className="goal-form" ref={form}>
      <div className="stack">
        <Field label="What is it for?" error={say("title")}>
          {(props) => (
            <input
              {...props}
              maxLength={100}
              value={plan.title}
              onChange={(event) => edit({ title: event.target.value })}
            />
          )}
        </Field>
        <div className="pair wide">
          <div className="stack-s">
            <Field label="How much do you need?" error={say("target")}>
              {(props) => (
                <MoneyBox
                  {...props}
                  value={plan.target}
                  onValue={(typed) => edit({ target: amount(typed) })}
                />
              )}
            </Field>
            <Shortcuts
              options={[
                ["1 lakh", "100000"],
                ["10 lakh", "1000000"],
                ["1 crore", "10000000"],
              ]}
              onPick={(target) => edit({ target })}
            />
          </div>
          <div className="stack-s">
            <Field label="By when?" error={say("target_date")}>
              {(props) => (
                <input
                  {...props}
                  type="date"
                  value={plan.target_date}
                  onChange={(event) =>
                    edit({ target_date: event.target.value })
                  }
                />
              )}
            </Field>
            <Shortcuts
              options={[3, 5, 10].map((years) => [
                `${years} years`,
                laterBy(state.as_of, years),
              ])}
              onPick={(target_date) => edit({ target_date })}
            />
          </div>
        </div>
        <div className="pair">
          <Field
            label="Added each month"
            hint="Enter 0 if you won’t add any."
            error={say("monthly")}
          >
            {(props) => (
              <MoneyBox
                {...props}
                value={plan.monthly}
                onValue={(typed) => edit({ monthly: amount(typed) })}
              />
            )}
          </Field>
          <Field
            label="Growth a year"
            hint="At 0%, the path only adds up what you put in."
            error={say("annual_return")}
          >
            {(props) => (
              <span className="unit-input">
                <input
                  {...props}
                  inputMode="decimal"
                  autoComplete="off"
                  value={plan.annual_return}
                  onChange={(event) =>
                    edit({
                      annual_return: event.target.value.replace(/[^\d.-]/g, ""),
                    })
                  }
                />
                <span aria-hidden="true">%</span>
              </span>
            )}
          </Field>
        </div>
        <Counted
          state={state}
          plan={plan}
          keepsCash={profile.liquidity === "separate"}
          cashProblem={wrong.cash}
          missing={tried && !counted}
          outside={current ? result?.unassigned_known_value : null}
          onChange={edit}
        />
      </div>
      <div className="stack goal-result" aria-busy={pending}>
        {error ? (
          <Notice error>{error}</Notice>
        ) : invalid || !result ? (
          <div className="goal-waiting">
            <p className="muted">
              {!plan.target || !plan.target_date
                ? "Enter an amount and a date, and the path appears here."
                : invalid
                  ? "Correct the marked field, and the path appears here."
                  : "Working it out…"}
            </p>
          </div>
        ) : (
          <Outcome plan={plan} result={result} />
        )}
        {differences && <Changes rows={differences} />}
        <TaskForm
          submit={goal ? "Use this plan" : "Set this goal"}
          beside={beside}
          onSubmit={async () => {
            setTried(true);
            if (invalid || !counted) {
              // The messages appear with the next paint. The first one gets the focus.
              requestAnimationFrame(() =>
                form.current
                  ?.querySelector<HTMLElement>('[aria-invalid="true"]')
                  ?.focus(),
              );
              throw new Error(
                invalid
                  ? "Correct the marked fields first."
                  : "Choose at least one holding, or some cash, to start from.",
              );
            }
            if (differences && !differences.length)
              throw new Error(
                "Nothing has changed, so there’s nothing to save.",
              );
            if (old && accepted !== old)
              throw new Error("Tick the box about older prices first.");
            const saved = await beforeSaving?.();
            const fields = {
              expected_revision: saved?.revision ?? state.setup.revision,
              plan: saved?.draft ?? plan,
              profile: saved?.profile ?? profile,
              acknowledge_stale: !!old,
            };
            await request("/goals/approve", {
              ...fields,
              request_id: approval.identify(fields),
            });
            await onSaved();
            approval.done();
          }}
        >
          {old && (
            <label className="tick">
              <input
                type="checkbox"
                checked={accepted === old}
                onChange={(event) =>
                  setAccepted(event.target.checked ? old : "")
                }
              />
              <span>{old} Start from there anyway.</span>
            </label>
          )}
        </TaskForm>
        <p className="muted small">
          This is a plan on paper. Kosh doesn’t move money or place orders.
        </p>
      </div>
    </div>
  );
}
