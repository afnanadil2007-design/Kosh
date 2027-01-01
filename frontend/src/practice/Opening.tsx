import { useState } from "react";
import { request, sameRequest } from "../shared/api";
import type { State } from "../shared/types";
import { Field, MoneyInput, TaskForm } from "../shared/controls";
import { day, time } from "../ui/format";
import type { Account } from "./order";

/** Starts a separate account with pretend cash, at the prices of a finished strategy test. */
export function Opening({
  state,
  wanted,
  taken,
  onOpened,
  onCancel,
}: {
  state: State;
  /** The test someone came here to practise with. */
  wanted: { run: string; line?: string } | null;
  /** The names in use, so a second account can be told apart. */
  taken: string[];
  onOpened: (account: Account) => Promise<void>;
  onCancel?: () => void;
}) {
  const tests = state.runs.filter((run) => run.report);
  const [chosen, setChosen] = useState(wanted?.run ?? "");
  const [cash, setCash] = useState("100000");
  const [name, setName] = useState(
    taken.length ? `Practice account ${taken.length + 1}` : "Practice account",
  );
  const [opening] = useState(sameRequest);
  const test = tests.find((run) => run.id === chosen) ?? tests[0];

  return (
    <section
      className="stack opening"
      data-focus="paper.account"
      aria-labelledby="opening"
    >
      <h2 id="opening">
        {onCancel
          ? "Start another practice account"
          : "Practise buying and selling with pretend money"}
      </h2>
      <p className="muted">
        You get a separate account with pretend cash and place each order
        yourself. See what an order costs, what the fee takes, and what happens
        when only half of it fills. Nothing here touches your portfolio.
      </p>
      {!test ? (
        <>
          <p className="notice">
            Practice orders use the prices from a strategy test, and this book
            has no finished test yet.
          </p>
          <a className="primary" href="#lab">
            Set up a test
          </a>
        </>
      ) : (
        <TaskForm
          submit="Start practising"
          pending="Opening…"
          beside={
            onCancel && (
              <button
                type="button"
                className="text-button muted"
                onClick={onCancel}
              >
                Cancel
              </button>
            )
          }
          onSubmit={async () => {
            if (!Number(cash)) throw new Error("Enter some pretend cash.");
            const fields = {
              name: name.trim() || "Practice account",
              cash: cash.trim(),
              experiment_id: test.id,
              ...(wanted?.run === test.id &&
                wanted.line && { family: wanted.line }),
              confirmed_simulation: true,
            };
            const account = await request<Account>("/paper", {
              ...fields,
              request_id: opening.identify(fields),
            });
            opening.done();
            await onOpened(account);
          }}
        >
          <MoneyInput
            label="Pretend cash to start with"
            hint="₹1 lakh is plenty to try a few orders."
            value={cash}
            onChange={setCash}
          />
          {tests.length > 1 && (
            <Field label="Prices from this test">
              {(props) => (
                <select
                  {...props}
                  value={test.id}
                  onChange={(event) => setChosen(event.target.value)}
                >
                  {tests.map((run) => (
                    <option key={run.id} value={run.id}>
                      {run.report!.rule}, {day(run.created_at)} at{" "}
                      {time(run.created_at)}
                    </option>
                  ))}
                </select>
              )}
            </Field>
          )}
          {taken.length > 0 && (
            <Field label="Name">
              {(props) => (
                <input
                  {...props}
                  maxLength={80}
                  value={name}
                  onChange={(event) => setName(event.target.value)}
                />
              )}
            </Field>
          )}
          <p className="small quiet">
            {test.report!.synthetic ? "Made-up sample prices" : "Past prices"}{" "}
            from {day(test.report!.end)}, the last day of your{" "}
            {test.report!.rule} test. They stay at that day.
          </p>
        </TaskForm>
      )}
    </section>
  );
}
