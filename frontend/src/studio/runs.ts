import type { TestDraft } from "../app/workspace";
import type { Run } from "../shared/types";
import { day } from "../ui/format";

export type Definition = Record<string, unknown>;

type Described = {
  name: string;
  definition: Definition;
  plain: string;
  warmup: number;
};
export type ReadyRules = Record<string, Described>;
export type RuleVersion = Described & { id: string };

/** A rule to test. `version` is set once its exact definition has been confirmed. */
export type Rule = Described & { key: string; version?: string };

export type Prices = {
  id: string;
  source_id?: string;
  revision: string;
  source_url: string;
  license: string;
  calendar: string;
  synthetic: boolean;
  sessions: string[];
  instruments: string[];
};

/** The same text for the same definition, whatever order its fields arrived in. */
const stable = (value: unknown): string =>
  Array.isArray(value)
    ? `[${value.map(stable).join()}]`
    : value !== null && typeof value === "object"
      ? `{${Object.entries(value)
          .sort(([a], [b]) => (a < b ? -1 : 1))
          .map(([key, item]) => `${key}:${stable(item)}`)
          .join()}}`
      : JSON.stringify(value);

/** Ready-made rules first, then the person's own. Confirming a rule twice lists it once. */
export function ruleList(ready: ReadyRules, versions: RuleVersion[]): Rule[] {
  const confirmed = new Map<string, RuleVersion>();
  for (const version of versions)
    if (!confirmed.has(stable(version.definition)))
      confirmed.set(stable(version.definition), version);
  const rules: Rule[] = Object.entries(ready).map(([key, rule]) => {
    const version = confirmed.get(stable(rule.definition));
    confirmed.delete(stable(rule.definition));
    return { ...rule, key, version: version?.id };
  });
  for (const version of confirmed.values())
    rules.push({ ...version, key: version.id, version: version.id });
  return rules;
}

/** Finds a rule by its key, by a confirmed version of it, or by the definition a run stored. */
export const findRule = (rules: Rule[], wanted: unknown) =>
  rules.find(
    (rule) =>
      rule.key === wanted ||
      (rule.version !== undefined && rule.version === wanted) ||
      (typeof wanted === "object" &&
        wanted !== null &&
        stable(rule.definition) === stable(wanted)),
  );

// Setting up a test --------------------------------------------------------

const COMFORTABLE = 100;
/** The engine's own 5 and 20 day rule needs this many earlier days, whichever rule is chosen. */
const LEAST = 21;

type Dates = NonNullable<TestDraft["dates"]>;

/** Leaves the rule enough earlier days and keeps the last 30% apart as a final check. */
export function usualDates(prices: Prices, rule: Rule): Dates | null {
  const { sessions } = prices;
  const need = Math.max(LEAST, rule.warmup);
  const first = Math.min(Math.max(COMFORTABLE, need), sessions.length - 5);
  if (first < need) return null;
  return {
    start: sessions[first]!,
    end: sessions.at(-1)!,
    // Whole-number arithmetic, because 360 * 0.7 is a hair under 252.
    check: sessions[first + Math.floor(((sessions.length - first) * 7) / 10)]!,
  };
}

/** Equal shares, except in the sample, whose documented test uses 70 and 30. */
export function usualSplit(prices: Prices, held: string[]) {
  const covered = held.filter((id) => prices.instruments.includes(id));
  if (prices.synthetic)
    return Object.fromEntries(
      covered.map((id) => [id, id === "KOSH-EQUITY" ? "70" : "30"]),
    );
  const share = Math.floor(100 / covered.length);
  return Object.fromEntries(
    covered.map((id, index) => [
      id,
      String(index ? share : 100 - share * (covered.length - 1)),
    ]),
  );
}

const scaled = (value: string, factor: number) =>
  String(Math.round(Number(value) * factor * 10_000) / 10_000);

/** The settings of a finished test, ready to change one thing and run again. */
export function draftOf(
  run: Run,
  rules: Rule[],
  prices: Prices[],
  held: string[],
): TestDraft {
  const spec = run.specification as Record<string, string>;
  const rule = findRule(rules, spec.strategy);
  const set = prices.find((item) => item.id === spec.dataset_id);
  const usual = {
    dates: rule && set ? usualDates(set, rule) : null,
    split: set ? usualSplit(set, held) : null,
  };
  const dates = {
    start: spec.start!,
    end: spec.end!,
    check: spec.validation_start ?? "",
  };
  const split = Object.fromEntries(
    Object.entries(
      run.specification.target_weights as Record<string, string>,
    ).map(([id, weight]) => [id, scaled(weight, 100)]),
  );
  // Settings that were left as usual stay that way, so they still follow the rule and prices.
  return {
    rule: rule?.key ?? null,
    prices: set?.id ?? null,
    dates: stable(dates) === stable(usual.dates) ? null : dates,
    money: spec.initial_cash!,
    split: stable(split) === stable(usual.split) ? null : split,
    fee: scaled(spec.commission_bps!, 0.01),
    gap: scaled(spec.slippage_bps!, 0.01),
    cadence: spec.rebalance === "quarterly" ? "quarterly" : "monthly",
  };
}

export type Plan =
  | { problem: string }
  | {
      problem: null;
      payload: Record<string, unknown>;
      days: number;
      checked: number;
      start: string;
      end: string;
    };

/** Turns the form into a request, or says in one sentence what is stopping it. */
export function planTest(
  draft: TestDraft,
  rule: Rule | undefined,
  prices: Prices | undefined,
  held: string[],
): Plan {
  if (!prices)
    return { problem: "Kosh needs daily prices for something you hold." };
  if (!rule) return { problem: "Choose a rule to test." };
  const { sessions } = prices;
  const need = Math.max(LEAST, rule.warmup);
  const usual = usualDates(prices, rule);
  if (!usual)
    return {
      problem: `This rule needs ${need} earlier days of prices, and there are ${sessions.length} days in all.`,
    };
  const dates = draft.dates ?? usual;
  const first = sessions.findIndex((date) => date >= dates.start);
  const after = sessions.findIndex((date) => date > dates.end);
  const last = (after < 0 ? sessions.length : after) - 1;
  if (first < 0 || last - first < 1)
    return { problem: "Choose a start and an end that have prices between." };
  if (first < need)
    return {
      problem: `This rule needs ${need} earlier days of prices. Start on ${day(sessions[need])} or later.`,
    };
  const check = dates.check
    ? sessions.findIndex((date) => date >= dates.check)
    : -1;
  if (dates.check && (check < first + 2 || check > last - 1))
    return {
      problem: "The final check has to start inside the test, or be left out.",
    };
  const split = Object.entries(draft.split ?? usualSplit(prices, held)).filter(
    ([id, value]) => prices.instruments.includes(id) && Number(value) > 0,
  );
  const total = split.reduce((sum, [, value]) => sum + Number(value), 0);
  if (!split.length)
    return { problem: "Give at least one investment a share of the money." };
  if (!(total <= 100))
    return { problem: "The shares add up to more than 100%." };
  if (!(Number(draft.money) > 0))
    return { problem: "Enter some pretend money to start with." };
  for (const cost of [draft.fee, draft.gap])
    if (!cost.trim() || !(Number(cost) >= 0 && Number(cost) <= 1))
      return { problem: "Each trading cost must be between 0% and 1%." };
  return {
    problem: null,
    days: last - first + 1,
    checked: check < 0 ? 0 : last - check + 1,
    start: sessions[first]!,
    end: sessions[last]!,
    payload: {
      dataset_id: prices.id,
      start: sessions[first],
      end: sessions[last],
      as_of: sessions[last],
      validation_start: check < 0 ? null : sessions[check],
      initial_cash: draft.money.trim(),
      initial_positions: {},
      target_weights: Object.fromEntries(
        split.map(([id, value]) => [id, scaled(value, 0.01)]),
      ),
      fast: 5,
      slow: 20,
      // The form speaks in percent. The engine takes basis points, 100 to a percent.
      commission_bps: scaled(draft.fee, 100),
      slippage_bps: scaled(draft.gap, 100),
      rebalance: draft.cadence,
      cashflows: [],
      quantity_steps: {},
    },
  };
}
