import { useState } from "react";
import { request, sameRequest } from "../shared/api";
import { Field, TaskForm } from "../shared/controls";
import { Segmented } from "../ui/Segmented";
import { Days } from "../ui/text";
import type { Definition, RuleVersion } from "./runs";
import "./studio.css";

const measures = {
  sma: "Average",
  ema: "Exponential average",
  close: "Closing price",
  highest: "Highest close",
  lowest: "Lowest close",
  rsi: "RSI",
  constant: "A fixed number",
} as const;
const comparisons = {
  crosses_above: "rises above",
  crosses_below: "falls below",
  greater_than: "is above",
  less_than: "is below",
} as const;
const opposite: Record<Comparison, Comparison> = {
  crosses_above: "crosses_below",
  crosses_below: "crosses_above",
  greater_than: "less_than",
  less_than: "greater_than",
};

type Comparison = keyof typeof comparisons;
/** `size` is a number of days, or the number itself for a fixed one. */
type Measure = { kind: keyof typeof measures; size: string };
type Condition = { left: Measure; operator: Comparison; right: Measure };

/** Builds the exact definition the engine reads. Each measure is declared once and reused. */
function compile(buy: Condition, sell: Condition): Definition {
  const indicators = new Map<string, object>();
  const operand = ({ kind, size }: Measure) => {
    if (kind === "close") return { kind: "price", reference: "close" };
    if (kind === "constant") return { kind: "constant", value: size };
    const name = `${kind}_${size}`;
    indicators.set(name, { name, kind, period: Number(size) });
    return { kind: "indicator", reference: name };
  };
  const condition = ({ left, operator, right }: Condition) => ({
    operator,
    left: operand(left),
    right: operand(right),
  });
  const [entry, exit] = [condition(buy), condition(sell)];
  return {
    schema_version: 1,
    version: 1,
    timeframe: "1d",
    sizing: "portfolio_target_weights",
    indicators: [...indicators.values()],
    entry,
    exit,
  };
}

type Raw = {
  indicators?: { name: string; kind: Measure["kind"]; period: number }[];
  entry?: RawCondition;
  exit?: RawCondition;
};
type RawCondition = { operator: string; left?: RawSide; right?: RawSide };
type RawSide = { kind: string; reference?: string; value?: string };

/** Reads a definition back into the form, or null when it says more than the form can show. */
function open(text: string | undefined) {
  if (!text) return null;
  try {
    const raw = JSON.parse(text) as Raw;
    const side = (item: RawSide | undefined): Measure => {
      if (item?.kind === "price") return { kind: "close", size: "" };
      if (item?.kind === "constant")
        return { kind: "constant", size: String(item.value) };
      const found = raw.indicators?.find((one) => one.name === item?.reference);
      if (!found || !Object.hasOwn(measures, found.kind)) throw new Error();
      return { kind: found.kind, size: String(found.period) };
    };
    const read = (item: RawCondition | undefined): Condition => {
      if (!item || !Object.hasOwn(comparisons, item.operator))
        throw new Error();
      return {
        left: side(item.left),
        operator: item.operator as Comparison,
        right: side(item.right),
      };
    };
    return { buy: read(raw.entry), sell: read(raw.exit) };
  } catch {
    return null;
  }
}

function MeasureField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: Measure;
  onChange: (value: Measure) => void;
}) {
  return (
    <div className="measure">
      <select
        aria-label={label}
        value={value.kind}
        onChange={(event) => {
          const kind = event.target.value as Measure["kind"];
          onChange({ kind, size: value.size || "20" });
        }}
      >
        {Object.entries(measures).map(([kind, name]) => (
          <option key={kind} value={kind}>
            {name}
          </option>
        ))}
      </select>
      {value.kind !== "close" && (
        <span className="unit-input" data-unit={value.kind}>
          <input
            type="number"
            min={value.kind === "constant" ? undefined : 2}
            max={value.kind === "constant" ? undefined : 5000}
            step={value.kind === "constant" ? "any" : 1}
            required
            aria-label={`${label}, ${value.kind === "constant" ? "number" : "days"}`}
            value={value.size}
            onChange={(event) =>
              onChange({ ...value, size: event.target.value })
            }
          />
          {value.kind !== "constant" && <span aria-hidden="true">days</span>}
        </span>
      )}
    </div>
  );
}

function ConditionField({
  legend,
  value,
  onChange,
}: {
  legend: string;
  value: Condition;
  onChange: (value: Condition) => void;
}) {
  return (
    <fieldset className="condition">
      <legend>{legend}</legend>
      <MeasureField
        label={`${legend}, first measure`}
        value={value.left}
        onChange={(left) => onChange({ ...value, left })}
      />
      <select
        aria-label={`${legend}, comparison`}
        value={value.operator}
        onChange={(event) =>
          onChange({ ...value, operator: event.target.value as Comparison })
        }
      >
        {Object.entries(comparisons).map(([key, name]) => (
          <option key={key} value={key}>
            {name}
          </option>
        ))}
      </select>
      <MeasureField
        label={`${legend}, second measure`}
        value={value.right}
        onChange={(right) => onChange({ ...value, right })}
      />
    </fieldset>
  );
}

const usual: Condition = {
  left: { kind: "sma", size: "10" },
  operator: "crosses_above",
  right: { kind: "sma", size: "50" },
};
const mirror = (buy: Condition): Condition => ({
  ...buy,
  operator: opposite[buy.operator],
});
const same = (a: Condition, b: Condition) =>
  JSON.stringify(a) === JSON.stringify(b);

/**
 * Writes one buy condition and one sell condition. Nothing is usable until the server has read
 * the rule back in plain words and the person has confirmed exactly that version.
 */
export function RuleForm({
  definition,
  onConfirm,
}: {
  /** A suggested rule to start from, as the JSON it arrived in. */
  definition?: string;
  onConfirm: (version: RuleVersion) => void;
}) {
  const [start] = useState(() => open(definition));
  const [buy, setBuy] = useState(start?.buy ?? usual);
  const [ownSell, setOwnSell] = useState<Condition | null>(
    start && !same(start.sell, mirror(start.buy)) ? start.sell : null,
  );
  /** Set while the rule is edited as data, or when it is too involved for the form. */
  const [data, setData] = useState<string | null>(
    definition && !start ? definition : null,
  );
  const [name, setName] = useState("My rule");
  const [checked, setChecked] = useState<{
    text: string;
    plain: string;
    warmup: number;
  } | null>(null);
  const [approval] = useState(sameRequest);
  const text =
    data ?? JSON.stringify(compile(buy, ownSell ?? mirror(buy)), null, 2);
  // An edit after the check makes it stale, so it has to be checked again.
  const current = checked?.text === text ? checked : null;

  return (
    <div className="stack rule-form">
      {data === null ? (
        <>
          <ConditionField legend="Buy when" value={buy} onChange={setBuy} />
          <div className="stack-s">
            <p className="label">Sell when</p>
            <Segmented
              label="Sell when"
              value={ownSell ? "own" : "opposite"}
              options={[
                ["opposite", "The opposite happens"],
                ["own", "Something else"],
              ]}
              onChange={(next) =>
                setOwnSell(next === "own" ? mirror(buy) : null)
              }
            />
          </div>
          {ownSell && (
            <ConditionField
              legend="Sell when"
              value={ownSell}
              onChange={setOwnSell}
            />
          )}
        </>
      ) : (
        <Field
          label="Rule as data (JSON)"
          hint="Conditions can be nested with and, or and not. Kosh accepts only this format and never runs code."
        >
          {(props) => (
            <textarea
              {...props}
              rows={12}
              className="code"
              spellCheck={false}
              value={data}
              onChange={(event) => setData(event.target.value)}
            />
          )}
        </Field>
      )}
      {current ? (
        <TaskForm
          submit="Confirm this rule"
          pending="Confirming…"
          onSubmit={async () => {
            const parsed = JSON.parse(text) as Definition;
            const saved = await request<{ id: string }>("/strategies/approve", {
              name: name.trim() || "My rule",
              definition: parsed,
              request_id: approval.identify([name, text]),
            });
            onConfirm({
              id: saved.id,
              name: name.trim() || "My rule",
              definition: parsed,
              plain: current.plain,
              warmup: current.warmup,
            });
          }}
        >
          <div className="notice" role="status">
            <p>
              <strong>Kosh reads this as:</strong> <Days>{current.plain}</Days>
            </p>
            <p className="small quiet">
              It needs {current.warmup} earlier days of prices to get going.
            </p>
          </div>
          <Field label="Name">
            {(props) => (
              <input
                {...props}
                maxLength={100}
                value={name}
                onChange={(event) => setName(event.target.value)}
              />
            )}
          </Field>
        </TaskForm>
      ) : (
        <TaskForm
          submit="Check the wording"
          pending="Checking…"
          secondary
          onSubmit={async () => {
            let parsed: unknown;
            try {
              parsed = JSON.parse(text);
            } catch {
              throw new Error("This isn’t valid JSON yet.");
            }
            const result = await request<{ plain: string; warmup: number }>(
              "/strategies/inspect",
              parsed,
            );
            setChecked({ text, plain: result.plain, warmup: result.warmup });
          }}
        />
      )}
      <button
        type="button"
        className="text-button muted"
        onClick={() => setData(data === null ? text : null)}
      >
        {data === null ? "Edit as data" : "Back to the form"}
      </button>
    </div>
  );
}
