import { ArrowRight } from "lucide-react";
import { workspace } from "../app/workspace";
import type { State } from "../shared/types";
import { GOAL_NAMES } from "../goal/names";
import { countable } from "../goal/plan";
import { inr, inrWhole, month, percent } from "../ui/format";
import { GoalPath } from "./GoalPath";
import type { Ask } from "./Overview";

function exploreGoal(state: State) {
  workspace.preview({
    kind: "goal",
    monthly: state.plan.monthly,
    target_date: state.plan.target_date,
    annual_return: state.plan.annual_return,
  });
  workspace.go("scenario");
}

/** Starts from what the person said brings them here. A goal is only one of the answers. */
export function NoGoal({
  state,
  onAsk,
  onRevise,
}: {
  state: State;
  onAsk: Ask;
  onRevise: () => void;
}) {
  const { purpose } = state.setup.profile;
  const name = GOAL_NAMES[purpose];
  const possible = countable(state);
  const goal = {
    title: name ? `Set a goal: ${name}` : "No goal yet",
    text: possible
      ? "Give some of this money a target and a date, and Kosh can show whether your plan reaches it."
      : "A goal is an amount, a date and what you start from. Once a balance is recorded, you can set one here.",
    action: possible ? "Set a goal" : "See how a goal works",
    open: possible ? onRevise : () => onAsk({}, "Show me an example of a goal"),
  };
  const first =
    purpose === "trading"
      ? {
          title: "Test a rule on past prices",
          text: "Strategy Studio replays a simple rule and compares it with just holding. It uses pretend money.",
          action: "Open Strategy Studio",
          open: () => workspace.go("lab"),
        }
      : purpose === "understand"
        ? {
            title: "See what a price change does",
            text: state.portfolio.holdings.length
              ? "Move the price of something you hold, and watch what happens to your total. Nothing is saved."
              : "Kosh can walk through it with two made-up funds before you add your own.",
            action: state.portfolio.holdings.length
              ? "Try it in Explore"
              : "Show me with made-up funds",
            open: state.portfolio.holdings.length
              ? () => workspace.show("explore.prices")
              : () => onAsk({}, "What if the market fell 10%?"),
          }
        : goal;
  return (
    <section className="panel empty" data-focus="overview.goal">
      <h2>{first.title}</h2>
      <p>{first.text}</p>
      <div className="actions">
        <button type="button" className="secondary" onClick={first.open}>
          {first.action}
        </button>
        {first !== goal && possible && (
          <button type="button" className="text-button" onClick={onRevise}>
            Set a goal
          </button>
        )}
      </div>
    </section>
  );
}

export function GoalSummary({
  state,
  onAsk,
  onRevise,
}: {
  state: State;
  onAsk: Ask;
  onRevise: () => void;
}) {
  const { active_goal: goal, goal_status: status } = state;
  if (!goal) return <NoGoal state={state} onAsk={onAsk} onRevise={onRevise} />;
  const end = status?.calculation?.scenario_value;
  const covered = status?.gap != null && Number(status.gap) === 0;
  return (
    <section
      className="panel stack goal-panel"
      aria-labelledby="goal"
      data-focus="overview.goal"
    >
      <div className="panel-head">
        <h2 id="goal">{goal.title}</h2>
        <span className="muted small">by {month(goal.target_date)}</span>
      </div>
      <div className="goal-status">
        <p>
          <strong>{inrWhole(end)}</strong> of {inrWhole(goal.target)} on your
          plan
        </p>
        {end != null && (
          <GoalPath
            points={status?.points ?? []}
            target={goal.target}
            end={end}
            date={goal.target_date}
          />
        )}
        <p className="small muted">
          <span className="key" data-key="now" /> {inr(status?.current)}{" "}
          assigned now
          <span className="key" data-key="path" /> {inr(goal.monthly)} a month
          {Number(goal.annual_return) !== 0 &&
            `, ${percent(goal.annual_return)} assumed growth`}
        </p>
      </div>
      <p>
        {status?.gap == null ? (
          status?.state === "deadline_reached" ? (
            "The date has passed. Review the goal to choose a new one."
          ) : (
            "The gap is unknown until every assigned holding has a price."
          )
        ) : covered ? (
          "This plan covers the target."
        ) : (
          <>
            <strong>{inrWhole(status.gap)} short</strong> if nothing changes.
          </>
        )}
      </p>
      <div className="actions">
        <button
          type="button"
          className="secondary"
          onClick={() => exploreGoal(state)}
        >
          Try a different path <ArrowRight size={15} aria-hidden="true" />
        </button>
        <button type="button" className="text-button" onClick={onRevise}>
          Edit goal
        </button>
      </div>
    </section>
  );
}
