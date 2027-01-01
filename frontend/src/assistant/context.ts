import type { PageContext, State } from "../shared/types";
import { day, naming } from "../ui/format";

/** Names what a page attached to a question, in the words that page uses. */
export function describe(context: PageContext, state: State): string {
  const on = context.selected_date ? `, ${day(context.selected_date)}` : "";
  if (context.article_id) return "Selected article";
  if (context.experiment_id) return `Strategy test${on}`;
  if (context.instrument) {
    const holding = state.portfolio.holdings.find(
      (item) => item.instrument === context.instrument,
    );
    return holding
      ? naming(holding.instrument, holding.name).name
      : context.instrument;
  }
  if (context.scenario_id) return "Saved what-if";
  if (context.goal_id || context.chart === "goal-path") {
    const goal = context.goal_id
      ? state.goals.find((item) => item.id === context.goal_id)
      : state.active_goal;
    return `${goal?.title ?? "Goal"}${on}`;
  }
  if (context.paper_order_id) return "Practice order";
  if (context.chart === "paper-funding") return "Practice funding";
  if (context.chart === "valuation") return "Portfolio value";
  if (context.chart === "cash") return "Cash";
  if (context.chart === "activity") return `Money in and out${on}`;
  if (context.action_id) return "Suggested check";
  return "This page";
}
