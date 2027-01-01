import type { ReactNode } from "react";
import type { Plan, Profile, State } from "../shared/types";
import { GOAL_NAMES } from "../goal/names";
import { count } from "../sources/observations";
import { countable } from "../goal/plan";
import { inr, inrWhole, month } from "../ui/format";
import { CASH } from "../ui/holdings";
import type { View } from "./views";

const DEPTH: Record<Profile["depth"], string> = {
  beginner: "The result, and why it comes out that way",
  familiar: "Just the result",
  detailed: "The result and its calculation",
};
const PURPOSE: Record<Profile["purpose"], string> = {
  wealth: GOAL_NAMES.wealth!,
  education: GOAL_NAMES.education!,
  home: GOAL_NAMES.home!,
  retirement: GOAL_NAMES.retirement!,
  understand: "Understanding what I own",
  trading: "Learning about strategies",
  other: "Something else",
  unsure: "Not decided yet",
};
const CONTRIBUTION: Record<Profile["contribution"], string> = {
  regular: "Adding money every month",
  irregular: "Adding money now and then",
  none: "Not adding money",
  unsure: "Not sure about adding money",
};
const CASH_USE: Record<Profile["liquidity"], string> = {
  available: "Some cash can go towards a goal",
  separate: "Cash stays out of goals",
  unsure: "Not sure about using cash for a goal",
};
const READING: Record<Profile["interests"], string> = {
  diversification: "Reading about spreading money out first",
  liquidity: "Reading about getting money when you need it first",
  costs: "Reading about fees and costs first",
};

function recorded(state: State) {
  const investments = state.allocation.filter((row) => row.instrument !== CASH);
  const { equity, known_subtotal, cash } = state.portfolio;
  const total = equity.value ?? known_subtotal.value;
  if (!investments.length && cash.value === null) return ["None yet"];
  return [
    `${count(investments.length, "investment")}${total === null ? "" : `, ${inr(total)}${equity.value === null ? " so far" : " with cash"}`}`,
    ...(cash.value === null
      ? ["Cash isn’t recorded, so it isn’t counted"]
      : []),
  ];
}

export function Check({
  state,
  profile,
  plan,
  onOpen,
}: {
  state: State;
  profile: Profile;
  plan: Plan;
  onOpen: (view: View) => void;
}) {
  const waiting = state.sources.filter((item) => item.status === "staged");
  const steady = profile.contribution === "regular" && Number(plan.monthly) > 0;
  const rows: { name: string; view: View; lines: ReactNode[] }[] = [
    { name: "Explanations", view: "you", lines: [DEPTH[profile.depth]] },
    { name: "Records", view: "records", lines: recorded(state) },
    {
      name: "Purpose",
      view: "purpose",
      lines: [
        (profile.purpose === "other" && profile.custom_purpose?.trim()) ||
          PURPOSE[profile.purpose],
      ],
    },
    {
      name: "Preferences",
      view: "preferences",
      lines: [
        steady
          ? `Adding ${inr(plan.monthly)} a month`
          : CONTRIBUTION[profile.contribution],
        CASH_USE[profile.liquidity],
        READING[profile.interests],
        ...(profile.note.trim() ? [`Your note: “${profile.note.trim()}”`] : []),
      ],
    },
  ];
  const possible = countable(state);
  const prepared = Number(plan.target) > 0 && !!plan.target_date;
  return (
    <>
      <header>
        <h1 tabIndex={-1}>Check your answers</h1>
        <p className="muted">
          Kosh uses them from here on. You can change any of them later in
          Settings.
        </p>
      </header>
      <dl className="panel rows answers">
        {rows.map((row) => (
          <div key={row.name}>
            <dt>{row.name}</dt>
            <dd>
              <div>
                {row.lines.map((line, index) => (
                  <p key={index}>{line}</p>
                ))}
              </div>
              <button
                type="button"
                className="text-button"
                aria-label={`Change ${row.name.toLowerCase()}`}
                onClick={() => onOpen(row.view)}
              >
                Change
              </button>
            </dd>
          </div>
        ))}
      </dl>
      {waiting.length > 0 && (
        <p className="notice">
          {count(waiting.length, "set of records is", "sets of records are")}{" "}
          still waiting for you to check, and{" "}
          {waiting.length > 1 ? "aren’t" : "isn’t"} counted yet.
        </p>
      )}
      <section className="panel goal-offer" aria-labelledby="goal-offer">
        <div>
          <h2 id="goal-offer">
            {prepared
              ? `Goal to look at: ${plan.title}`
              : "Set a goal, if you like"}
          </h2>
          <p className="muted">
            {prepared
              ? `${inrWhole(plan.target)} by ${month(plan.target_date)}. It isn’t set until you confirm it.`
              : possible
                ? "Pick an amount and a date, and see whether your plan gets there."
                : "You can set one once your records include a price or some cash."}
          </p>
        </div>
        {possible && (
          <button
            type="button"
            className="secondary"
            onClick={() => onOpen("goal")}
          >
            {prepared ? "Look at this goal" : "Set a goal"}
          </button>
        )}
      </section>
      <p className="muted small">
        Kosh answers questions on this computer. A hosted AI model, if you turn
        one on in Settings, is used only in the fictional sample book.
      </p>
    </>
  );
}
