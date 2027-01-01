import { useState, type ReactNode } from "react";
import { ArrowUpRight } from "lucide-react";
import { ROUTES, TESTED_PROMPTS } from "../app/routes";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import type { State } from "../shared/types";
import { Segmented } from "../ui/Segmented";
import { Strip } from "../ui/Strip";
import { inr, inrWhole, month, naming, percent } from "../ui/format";
import { balances, CASH, colours } from "../ui/holdings";
import type { Session } from "./session";
import { useCardTools } from "./tools";

function Ask({ question, children }: { question: string; children: string }) {
  const { ask } = useCardTools();
  return (
    <button type="button" className="tile-ask" onClick={() => ask(question)}>
      {children} <ArrowUpRight size={15} aria-hidden="true" />
    </button>
  );
}

function Tile({
  title,
  plan,
  children,
}: {
  title: string;
  plan?: boolean;
  children: ReactNode;
}) {
  return (
    <section className="start-tile" aria-label={title} data-plan={plan}>
      <h3>{title}</h3>
      {children}
    </section>
  );
}

function Mix({ state }: { state: State }) {
  const total = state.portfolio.equity.value;
  const paint = colours(state);
  // In the order Overview draws them, with cash last.
  const rows = balances(state).sort(
    (a, b) =>
      Number(a.instrument === CASH) - Number(b.instrument === CASH) ||
      Number(b.value ?? -1) - Number(a.value ?? -1),
  );
  const [first] = rows;
  if (total === null || !first?.share_pct) return null;
  const largest = naming(first.instrument, first.name);
  return (
    <Tile title="Your portfolio">
      <p className="tile-figure">{inr(total)}</p>
      <Strip
        scale={Number(total)}
        parts={rows.map((row) => ({
          id: row.instrument,
          label: naming(row.instrument, row.name).name,
          size: Number(row.value ?? 0),
          colour: paint(row.instrument),
        }))}
      />
      <p className="small muted">
        {percent(first.share_pct)} is in{" "}
        {largest.code ? "a holding with no verified name" : largest.name}.
      </p>
      <Ask question="How is my portfolio spread?">Explain the split</Ask>
    </Tile>
  );
}

function Goal({ state }: { state: State }) {
  const { active_goal: goal, goal_status: status } = state;
  const end = status?.calculation?.scenario_value;
  if (!goal || end == null || status?.gap == null) return null;
  const scale = Math.max(Number(goal.target), Number(end)) || 1;
  const width = (value: string | null | undefined) =>
    `${(Number(value ?? 0) / scale) * 100}%`;
  const short = Number(status.gap) > 0;
  return (
    <Tile title={goal.title}>
      <p className="tile-figure">{inrWhole(end)}</p>
      <div className="goal-track" aria-hidden="true">
        <span style={{ width: width(end) }} />
        <span style={{ width: width(status.current) }} />
        <i style={{ left: width(goal.target) }} />
      </div>
      <p className="small muted">
        {short
          ? `by ${month(goal.target_date)}, ${inrWhole(status.gap)} short`
          : `by ${month(goal.target_date)}, which covers it`}
      </p>
      {short ? (
        <Ask question="How much do I need each month to reach my goal?">
          Ways to close it
        </Ask>
      ) : (
        <Ask question="How is my goal going?">Explain the plan</Ask>
      )}
    </Tile>
  );
}

const FALLS = [
  ["10", "10%"],
  ["20", "20%"],
  ["40", "40%"],
] as const;

function PriceFall({ state }: { state: State }) {
  const [size, setSize] = useState<(typeof FALLS)[number][0]>("20");
  const [largest] = balances(state)
    .filter((row) => row.instrument !== CASH && row.value !== null)
    .sort((a, b) => Number(b.value) - Number(a.value));
  if (!largest) return null;
  const { name, code } = naming(largest.instrument, largest.name);
  const subject = code ? "my largest investment" : name;
  return (
    <Tile title="What if a price fell?" plan>
      <p className="tile-subject">
        <span
          className="key"
          style={{ background: colours(state)(largest.instrument) }}
        />
        {code ? "Your largest investment" : name}
      </p>
      <Segmented
        label="Size of the fall"
        options={FALLS}
        value={size}
        onChange={setSize}
      />
      <p className="small muted">Nothing you’ve recorded changes.</p>
      <Ask question={`What if ${subject} fell by ${size}%?`}>Work it out</Ask>
    </Tile>
  );
}

/** Where a conversation begins: what is recorded now, and something to try with it. */
export function Start({ session, full }: { session: Session; full: boolean }) {
  const { ask, state } = useCardTools();
  const { page, route } = useStore(workspace);
  const { history } = useStore(session);
  const prompts =
    route === "lab" && state.runs.some((run) => run.report)
      ? TESTED_PROMPTS
      : ROUTES[route === "ai" ? "ai" : page].prompts;
  if (history === "loading" || history === "idle")
    return (
      <div className="chat-start" role="status">
        <span className="skeleton" />
        <span className="sr-only">Loading your conversations…</span>
      </div>
    );
  return (
    <div className="chat-start">
      <h2>What would you like to look at?</h2>
      <p>
        I can open pages, work out what-ifs and explain what’s on screen. I
        can’t trade, and I never read your Journal.
      </p>
      {full && (
        <div className="start-tiles">
          <Mix state={state} />
          <Goal state={state} />
          <PriceFall state={state} />
        </div>
      )}
      <div className="suggestions">
        {prompts.map((question) => (
          <button
            key={question}
            type="button"
            className="chip"
            onClick={() => ask(question)}
          >
            {question}
          </button>
        ))}
      </div>
    </div>
  );
}
