import { useState } from "react";
import { Segmented } from "../ui/Segmented";
import { OUTCOMES } from "./order";

type Cell = "filled" | "waiting" | "unknown" | "refused";
const UNITS = 10;

/** Ten units at ₹250 with a 0.1% fee, in each way an order can go here. */
const CASES = {
  fill: {
    label: "All fill",
    title: "10 of 10 units filled",
    cells: () => "filled",
    paid: ["You pay", "₹2,502.50"],
    now: OUTCOMES.fill!.hint,
  },
  partial: {
    label: "Half fill",
    title: "5 of 10 units filled",
    cells: (at) => (at < 5 ? "filled" : "waiting"),
    paid: ["Paid so far", "₹1,251.25"],
    now: OUTCOMES.partial!.hint,
  },
  timeout_after_accept: {
    label: "No reply",
    title: "The order went, and no answer came back",
    cells: () => "unknown",
    paid: ["Paid so far", "Not known yet"],
    now: OUTCOMES.timeout_after_accept!.hint,
  },
  refuse: {
    label: "Refused",
    title: "0 of 10 units filled",
    cells: () => "refused",
    paid: ["You pay", "₹0"],
    now: OUTCOMES.refuse!.hint,
  },
} satisfies Record<
  string,
  {
    label: string;
    title: string;
    cells: (at: number) => Cell;
    paid: [string, string];
    now: string;
  }
>;
type Case = keyof typeof CASES;

/** One order from start to finish. The figures are invented, and the panel says so. */
export function Example() {
  const [chosen, setChosen] = useState<Case>("partial");
  const { title, cells, paid, now } = CASES[chosen];
  return (
    <section className="order-example" aria-labelledby="example">
      <div className="panel-head">
        <h2 id="example">What an order can do</h2>
        <span className="muted small">Made-up figures</span>
      </div>
      <Segmented
        label="How the order goes"
        value={chosen}
        options={(Object.keys(CASES) as Case[]).map((key) => [
          key,
          CASES[key].label,
        ])}
        onChange={setChosen}
      />
      <div className="fill-diagram" aria-live="polite">
        <strong>{title}</strong>
        <div className="fill-cells" aria-hidden="true">
          {Array.from({ length: UNITS }, (_, at) => (
            <span key={at} data-cell={cells(at)} />
          ))}
        </div>
        <p className="muted small">{now}</p>
      </div>
      <dl className="facts">
        <div>
          <dt>10 units at ₹250</dt>
          <dd>₹2,500</dd>
        </div>
        <div>
          <dt>Fee, 0.1%</dt>
          <dd>₹2.50</dd>
        </div>
        <div className="sum">
          <dt>{paid[0]}</dt>
          <dd>{paid[1]}</dd>
        </div>
      </dl>
    </section>
  );
}
