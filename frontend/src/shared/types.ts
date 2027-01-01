import type { components } from "../schema";
type Model<K extends keyof components["schemas"]> = components["schemas"][K];
export type Figure = Model<"Figure">;
export type Holding = Model<"CompanionHolding">;
export type Portfolio = Model<"CompanionPortfolio">;
export type Profile = Model<"Profile">;
export type Plan = Omit<Model<"Plan">, "assignments"> & {
  assignments: Record<string, string>;
};
export type Setup = Omit<Model<"Setup">, "profile" | "draft"> & {
  profile: Profile;
  draft: Plan;
};
export type Goal = Model<"Goal">;
export type Preview = Model<"GoalPreviewResponse">;
export type Source = Model<"SourceRecord">;
export type ToolFigure = Model<"ToolFigure">;
export type Answer = Model<"AssistantAnswer">;
export type StrategyReport = Model<"StrategyReport">;
export type LineReport = Model<"LineReport">;
// Frozen versioned engine artifacts have their own domain validation in portfolio_lab.py.
export interface CurvePoint {
  date: string;
  equity: string;
  cash: string;
  positions: Record<string, string>;
  external_flow: string;
  drawdown_pct?: string;
  orders: Record<string, unknown>[];
  next_orders: Record<string, string>;
  next_rule: string;
}
export interface Segment {
  evaluation_segments?: Record<string, unknown>;
  curve: CurvePoint[];
  fills: Record<string, unknown>[];
  initial: string;
  final: string;
  total_costs: string;
  mean_exposure_pct?: string;
  turnover_pct?: string;
  max_drawdown_pct: string;
  flow_adjusted_return_pct: string;
}
/** The full record of one strategy test. Lists and answers use its short StrategyReport. */
export interface Run {
  id: string;
  status: string;
  created_at: string;
  specification: Record<string, unknown>;
  error: string | null;
  result: {
    dataset: Record<string, unknown>;
    families: { sma: Segment; rebalance: Segment; rules?: Segment };
    baseline: Segment;
    limitations?: string[];
    result_hash?: string;
    evidence_quality?: {
      version: number;
      coverage: { valued_sessions: number; assets: number };
      warmup: { required_sessions: number; available_sessions: number };
      validation: { start: string | null; sessions: number };
      holdout: string;
      cost_sensitivity: {
        status: string;
        commission_bps?: string;
        slippage_bps?: string;
        families?: Record<string, { final?: string; error?: string }>;
      };
    };
  } | null;
}
export interface Scenario {
  id: string;
  name: string;
  plan: Plan;
  weights: Record<string, string>;
  result: Preview;
}

export type State = Omit<Model<"CompanionState">, "setup" | "plan"> & {
  setup: Setup;
  plan: Plan;
};

export type PageContext = components["schemas"]["AssistantContext"];
export type ExploreContext = Pick<
  components["schemas"]["AssistantRequest"],
  "scenario_draft" | "scenario_pending"
>;
