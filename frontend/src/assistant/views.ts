import type { Answer, State } from "../shared/types";

export type View = NonNullable<Answer["view"]>;
type GoalView = Extract<View, { kind: "goal" }>;
type StrategyView = Extract<View, { kind: "strategy" }>;
function current(answer: Answer, state: State) {
  return (
    answer.book_id === state.setup.book_id &&
    answer.book_revision === state.setup.revision &&
    answer.as_of === state.as_of
  );
}

const identity = /^[A-Za-z0-9_-]{1,100}$/;
function amount(value: unknown): value is string {
  return typeof value === "string" && /^\d{1,24}(\.\d{1,8})?$/.test(value);
}
function rate(value: unknown) {
  return typeof value === "string" && /^-?\d{1,3}(\.\d{1,8})?$/.test(value);
}
function day(value: unknown): value is string {
  return (
    typeof value === "string" &&
    /^\d{4}-\d\d-\d\d$/.test(value) &&
    Number.isFinite(Date.parse(value)) &&
    new Date(value).toISOString().slice(0, 10) === value
  );
}

function path(rows: GoalView["points"], start: string) {
  return (
    Array.isArray(rows) &&
    rows.length >= 2 &&
    rows.length <= 602 &&
    rows[0]?.date === start &&
    rows.every(
      (p, i) =>
        p &&
        Object.keys(p).length === 3 &&
        day(p.date) &&
        (!i || p.date > rows[i - 1]!.date) &&
        amount(p.scenario) &&
        amount(p.contributions),
    )
  );
}

function goal(view: GoalView, answer: Answer, state: State) {
  if (
    view.action !== "scenario" ||
    view.goal_id !== state.active_goal?.id ||
    view.goal_id !== answer.context.goal_version ||
    view.target !== state.plan.target ||
    !amount(view.target) ||
    !amount(view.monthly) ||
    !amount(view.gap) ||
    !rate(view.annual_return) ||
    !["confirmed", "draft"].includes(view.basis) ||
    !path(view.points, view.as_of) ||
    !Array.isArray(view.baseline)
  )
    return false;
  if (view.baseline.length) {
    if (
      !path(view.baseline, view.as_of) ||
      view.baseline.length !== view.points.length ||
      view.baseline.some((p, i) => view.points[i]!.date !== p.date) ||
      !amount(view.baseline_monthly) ||
      !amount(view.baseline_gap) ||
      !rate(view.baseline_rate)
    )
      return false;
  } else if (
    view.baseline_gap !== null ||
    view.baseline_monthly !== null ||
    view.baseline_rate !== null ||
    view.basis === "draft"
  )
    return false;

  const refs = new Map(
    answer.tools.flatMap((t) =>
      (t.figures ?? []).map((f) => [f.ref, f.value] as const),
    ),
  );
  if (answer.tools.some((t) => t.name === "compare_contribution")) {
    const prefix = "comparison:" + view.result_id + ":";
    return (
      refs.get(prefix + "new_gap") === view.gap &&
      refs.get(prefix + "new_monthly") === view.monthly &&
      refs.get(prefix + "base_gap") === view.baseline_gap &&
      refs.get(prefix + "base_monthly") === view.baseline_monthly
    );
  }
  const snapshot = answer.context.scenario_snapshot;
  const prefix = snapshot ? "scenario:" : "goal:";
  return (
    view.result_id === (snapshot || view.goal_id) &&
    refs.get(prefix + "gap") === view.gap &&
    refs.get(prefix + "endpoint") === view.points.at(-1)?.scenario &&
    (snapshot
      ? refs.get("scenario:monthly") === view.monthly
      : view.monthly === state.plan.monthly &&
        view.annual_return === state.plan.annual_return)
  );
}

/** The finished test an answer is about, when this book still has it. */
export const testFor = (state: State, view: StrategyView) =>
  state.runs.find(
    ({ id, report }) =>
      id === view.result_id &&
      report?.lines.some((item) => item.line === view.family),
  )?.report;

function strategy(view: StrategyView, answer: Answer, state: State) {
  if (
    view.action !== "lab" ||
    view.result_id !== answer.context.experiment_id ||
    !["sma", "rebalance", "rules", "baseline"].includes(view.family) ||
    view.family !== (answer.context.strategy_family ?? "sma") ||
    !answer.tools.some((t) =>
      ["get_experiment", "run_strategy_comparison"].includes(t.name),
    )
  )
    return false;
  const figures = answer.tools
    .filter((t) =>
      ["get_experiment", "run_strategy_comparison"].includes(t.name),
    )
    .flatMap((t) => t.figures ?? [])
    .filter((f) => f.ref.startsWith("experiment:"));
  const family = view.family === "baseline" ? "buy_hold" : view.family;
  if (
    !figures.some((f) => f.ref.startsWith("experiment:" + family + ":")) ||
    figures.some(
      (f) => f.sources?.length !== 1 || f.sources[0] !== view.result_id,
    )
  )
    return false;
  return !!testFor(state, view);
}

const base = [
  "version",
  "book_id",
  "turn_id",
  "revision",
  "as_of",
  "kind",
  "action",
  "currency",
  "result_id",
];
const goalFields = [
  "goal_id",
  "target",
  "monthly",
  "annual_return",
  "gap",
  "baseline",
  "points",
  "baseline_gap",
  "baseline_rate",
  "baseline_monthly",
  "basis",
];
export async function decodeView(
  answer: Answer,
  state: State,
): Promise<View | null> {
  const v = answer.view;
  if (
    !v ||
    !current(answer, state) ||
    v.version !== 1 ||
    v.book_id !== answer.book_id ||
    v.turn_id !== answer.id ||
    v.revision !== answer.book_revision ||
    v.as_of !== answer.as_of ||
    !day(v.as_of) ||
    v.currency !== "INR" ||
    typeof v.result_id !== "string" ||
    !identity.test(v.result_id) ||
    typeof v.component_id !== "string" ||
    !/^[a-f0-9]{64}$/.test(v.component_id) ||
    answer.context?.source_version !== state.portfolio_version
  )
    return null;
  const keys = [...base];
  switch (v.kind) {
    case "goal":
      if (!goal(v, answer, state)) return null;
      keys.push(...goalFields);
      break;
    case "strategy":
      if (!strategy(v, answer, state)) return null;
      keys.push("family");
      break;
    case "portfolio":
      if (
        !["sources", "overview"].includes(v.action) ||
        v.result_id !== state.portfolio_version ||
        !answer.tools.some((t) => t.name === "get_holdings")
      )
        return null;
      break;
    default:
      return null;
  }
  if (
    Object.keys(v).length !== keys.length + 1 ||
    !keys.every((k) => Object.hasOwn(v, k))
  )
    return null;
  // All fields use the server's bounded ASCII vocabulary. Mirror its sorted compact JSON.
  if (!globalThis.crypto?.subtle) return null;
  const json = JSON.stringify(
    v,
    [...keys, "date", "scenario", "contributions"].sort(),
  );
  const bytes = await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(json),
  );
  const hash = Array.from(new Uint8Array(bytes), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
  return hash === v.component_id ? v : null;
}
