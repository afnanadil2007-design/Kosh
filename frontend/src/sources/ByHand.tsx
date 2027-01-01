import { useEffect, useRef, useState } from "react";
import { Plus, X } from "lucide-react";
import { today } from "../ui/format";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import { requestId } from "../shared/api";
import { Field, TaskForm } from "../shared/controls";

type Line = { key: number; isin: string; units: string; price: string };
export type Typed = {
  text: string;
  provider: "manual-entry";
  source: "Manual records";
  account: string;
};

const HEADER =
  "version,original_id,account_id,effective_at,kind,instrument,quantity,amount,fee,currency,basis,price";
const ISIN = /^IN[A-Z0-9]{9}\d$/;
const NUMBER = /^\d+(\.\d{1,8})?$/;
const plain = (value: string) => value.replace(/[₹,\s]/g, "");
const code = (value: string) =>
  value
    .trim()
    .toUpperCase()
    .replace(/^ISIN:/, "");
const blank = (line: Line) =>
  !(line.isin.trim() || line.units.trim() || line.price.trim());

/** What to correct in one investment, in the words shown under its fields. */
function problems(line: Line, above: Line[]) {
  const isin = code(line.isin);
  const units = plain(line.units);
  const price = plain(line.price);
  return {
    isin: !ISIN.test(isin)
      ? "12 characters, starting with IN"
      : above.some((other) => code(other.isin) === isin)
        ? "Already listed above"
        : undefined,
    units: NUMBER.test(units) ? undefined : "A number, or 0 if you sold it all",
    price:
      !price || (NUMBER.test(price) && Number(price) > 0)
        ? undefined
        : "A number above zero",
  };
}

/** One row of the same CSV that a file import uses, so both take one path through the server. */
const row = (
  date: string,
  kind: string,
  cells: Partial<Record<string, string>>,
) =>
  HEADER.split(",")
    .map(
      (name) =>
        ({
          version: "kosh-observation-v1",
          effective_at: date,
          kind,
          currency: "INR",
          ...cells,
        })[name] ?? "",
    )
    .join(",");

/** For someone reading a statement: what they hold, how many units and any cash, on one date. */
export function ByHand({
  account,
  onReady,
  onFilled,
}: {
  account: string;
  onReady: (typed: Typed) => Promise<void>;
  /** The assistant has put something in the form, so it should be the one showing. */
  onFilled: () => void;
}) {
  // Each form gives its records their own numbers, so typing a balance again later is a new
  // record that corrects the earlier one, and pressing the button twice is not.
  const [entry] = useState(requestId);
  const [date, setDate] = useState(today);
  const [lines, setLines] = useState<Line[]>([
    { key: 0, isin: "", units: "", price: "" },
  ]);
  const [cash, setCash] = useState("");
  const [checked, setChecked] = useState(false);
  const form = useRef<HTMLDivElement>(null);
  const next = useRef(1);
  const { typed } = useStore(workspace);
  // The assistant can fill in a balance. It never replaces something already typed.
  useEffect(() => {
    if (!typed) return;
    const { isin, units, cash: amount } = typed;
    if (isin || units)
      setLines((before) => {
        const line = { key: next.current++, isin, units, price: "" };
        return [...before.filter((item) => !blank(item)), line];
      });
    if (amount) setCash(amount);
    onFilled();
    workspace.set({ typed: null });
  }, [typed, onFilled]);

  const change = (key: number, part: Partial<Line>) =>
    setLines(
      lines.map((line) => (line.key === key ? { ...line, ...part } : line)),
    );
  const filled = lines.filter((line) => !blank(line));
  // Empty lines are skipped, unless there is nothing else to save.
  const nothing = !filled.length && !cash.trim();
  const toCheck = nothing ? lines.slice(0, 1) : filled;
  const wrongWith = (line: Line) =>
    problems(line, toCheck.slice(0, toCheck.indexOf(line)));
  const cashProblem =
    cash.trim() && !NUMBER.test(plain(cash))
      ? "Use numbers only, such as 2500"
      : undefined;

  return (
    <div ref={form}>
      <TaskForm
        submit="Check these records"
        pending="Checking…"
        onSubmit={async () => {
          setChecked(true);
          if (
            cashProblem ||
            toCheck.some((line) => Object.values(wrongWith(line)).some(Boolean))
          ) {
            // The messages appear with the next paint. The first one gets the focus.
            requestAnimationFrame(() =>
              form.current
                ?.querySelector<HTMLElement>('[aria-invalid="true"]')
                ?.focus(),
            );
            return;
          }
          const rows = filled.map((line) =>
            row(date, "holding", {
              original_id: `typed-${entry}-${line.key}`,
              account_id: account,
              instrument: `ISIN:${code(line.isin)}`,
              quantity: plain(line.units),
              price: plain(line.price),
            }),
          );
          if (cash.trim())
            rows.push(
              row(date, "cash", {
                original_id: `typed-${entry}-cash`,
                account_id: account,
                amount: plain(cash),
              }),
            );
          await onReady({
            text: `${[HEADER, ...rows].join("\n")}\n`,
            provider: "manual-entry",
            source: "Manual records",
            account,
          });
        }}
      >
        <Field label="Date of these records">
          {(props) => (
            <input
              {...props}
              className="brief-field"
              type="date"
              required
              max={today()}
              value={date}
              onChange={(event) => setDate(event.target.value)}
            />
          )}
        </Field>
        <fieldset className="entries">
          <legend className="label">Investments</legend>
          {lines.map((line, index) => {
            const wrong: Partial<ReturnType<typeof problems>> =
              checked && toCheck.includes(line) ? wrongWith(line) : {};
            return (
              <div key={line.key} className="entry">
                <Field
                  label="ISIN"
                  hint={
                    index === 0
                      ? "The 12-character ID on your statement"
                      : undefined
                  }
                  error={wrong.isin}
                >
                  {(props) => (
                    <input
                      {...props}
                      maxLength={17}
                      autoComplete="off"
                      spellCheck={false}
                      placeholder="INE…"
                      value={line.isin}
                      onChange={(event) =>
                        change(line.key, { isin: event.target.value })
                      }
                    />
                  )}
                </Field>
                <Field label="Units" error={wrong.units}>
                  {(props) => (
                    <input
                      {...props}
                      inputMode="decimal"
                      autoComplete="off"
                      value={line.units}
                      onChange={(event) =>
                        change(line.key, { units: event.target.value })
                      }
                    />
                  )}
                </Field>
                <Field label="Price per unit" error={wrong.price}>
                  {(props) => (
                    <div className="money-input">
                      <span aria-hidden="true">₹</span>
                      <input
                        {...props}
                        inputMode="decimal"
                        autoComplete="off"
                        placeholder="Optional"
                        value={line.price}
                        onChange={(event) =>
                          change(line.key, { price: event.target.value })
                        }
                      />
                    </div>
                  )}
                </Field>
                {lines.length > 1 && (
                  <button
                    type="button"
                    className="icon-button"
                    aria-label={`Remove investment ${index + 1}`}
                    onClick={() =>
                      setLines(lines.filter((item) => item.key !== line.key))
                    }
                  >
                    <X size={17} aria-hidden="true" />
                  </button>
                )}
              </div>
            );
          })}
          <button
            type="button"
            className="text-button"
            onClick={() =>
              setLines([
                ...lines,
                { key: next.current++, isin: "", units: "", price: "" },
              ])
            }
          >
            <Plus size={16} aria-hidden="true" />
            Add another investment
          </button>
        </fieldset>
        <Field
          label="Cash balance (optional)"
          hint="Enter 0 if there is none. Left empty, it counts as unknown, not zero."
          error={checked ? cashProblem : undefined}
        >
          {(props) => (
            <div className="money-input brief-field">
              <span aria-hidden="true">₹</span>
              <input
                {...props}
                inputMode="decimal"
                autoComplete="off"
                value={cash}
                onChange={(event) => setCash(event.target.value)}
              />
            </div>
          )}
        </Field>
      </TaskForm>
    </div>
  );
}
