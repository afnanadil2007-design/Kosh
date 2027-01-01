import { useState } from "react";
import { Check, Copy, LoaderCircle, RotateCw } from "lucide-react";
import { ELEMENTS, ROUTES, type Intent } from "../app/routes";
import type { Answer } from "../shared/types";
import { useStore } from "../app/store";
import { Prose } from "../ui/text";
import { time } from "../ui/format";
import { CardView } from "./cards";
import { Evidence, Proposals } from "./Evidence";
import type { Act, Live, Session } from "./session";
import { useCardTools } from "./tools";
import { useCountdown } from "./useCountdown";

const verbs: Record<Act, [string, string]> = {
  running: ["Opening", "Showing"],
  done: ["Opened", "Showed"],
  failed: ["Couldn’t open", "Couldn’t show"],
  skipped: ["Open", "Show"],
};

function describe(intent: Intent, act: Act): string {
  const [open, show] = verbs[act];
  switch (intent.kind) {
    case "navigate":
      return `${open} ${ROUTES[intent.route].title}`;
    case "focus_element":
      return `${show} ${ELEMENTS[intent.element].label} in ${ROUTES[intent.route].title}`;
    case "select_view":
      return `${show} the ${intent.view} view`;
    case "show_scenario":
      return `${show} the what-if in Explore`;
    case "clear_scenario":
      return act === "done" ? "Cleared the what-if" : "Clear the what-if";
    case "show_test":
      return `${show} the test in Strategy Studio`;
    case "draft_records":
      return {
        running: "Filling in the records form",
        done: "Filled in the records form",
        failed: "Couldn’t fill in the records form",
        skipped: "Fill in the records form",
      }[act];
    case "draft_test":
      return {
        running: "Filling in the test form",
        done: "Filled in the test form",
        failed: "Couldn’t fill in the test form",
        skipped: "Fill in the test form",
      }[act];
    case "draft_order":
      return {
        running: "Filling in the practice order",
        done: "Filled in the practice order",
        failed: "Couldn’t fill in the practice order",
        skipped: "Fill in the practice order",
      }[act];
  }
}

/** Says what the interface really did. Past requests become buttons and never replay. */
function Acts({ intents, session }: { intents: Intent[]; session: Session }) {
  const { acts } = useStore(session);
  if (!intents.length) return null;
  return (
    <ul className="acts">
      {intents.map((intent) => {
        const act = acts[intent.id] ?? "skipped";
        return (
          <li key={intent.id} data-act={act}>
            {act === "done" && <Check size={15} aria-hidden="true" />}
            {act === "running" && (
              <LoaderCircle className="spin" size={15} aria-hidden="true" />
            )}
            {act === "done" || act === "running" ? (
              <span>{describe(intent, act)}</span>
            ) : (
              <>
                {act === "failed" && <span>{describe(intent, act)}.</span>}
                <button
                  type="button"
                  className="chip"
                  onClick={() => void session.repeat(intent)}
                >
                  {act === "failed" ? "Try again" : describe(intent, act)}
                </button>
              </>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function source(turn: Answer): string {
  const model = turn.actual_model ?? turn.model;
  if (turn.mode === "model") return model ? `AI · ${model}` : "AI-assisted";
  if (turn.agent?.read_as) return "AI understood it, Kosh answered it";
  if (turn.mode === "cancelled") return "Stopped";
  if (turn.mode === "unavailable") return "AI unavailable, answered locally";
  switch (turn.agent?.routing) {
    case "ai_off":
      return "Local, without AI";
    case "ai_needs_consent":
      return "Local, AI needs your permission";
    case "ai_quota":
      return "Local, AI allowance used up";
    case "ai_waiting":
      return "Local, AI was waiting";
    case "ai_unavailable":
      return "Local, AI unavailable";
    case "ai_unconfirmed":
      return "Local, AI answer not shown";
    default:
      return "Answered on this computer";
  }
}

/** Kosh's steps in plain words. An older answer can hold one that isn't listed here. */
const STEPS: Record<string, string> = {
  get_workspace_context: "Looked at the open page",
  get_portfolio_summary: "Added up your recorded balances",
  get_performance: "Worked out your return",
  get_goal: "Read your saved goal",
  list_holdings: "Listed your investments by value",
  find_holding: "Read one investment",
  explain_feature: "Looked up what a page is for",
  show_example: "Used a made-up example",
  simulate_market_shock: "Worked out a price move",
  simulate_goal_path: "Worked out a different goal plan",
  reach_goal: "Worked out how to reach your goal",
  compare_allocation: "Worked out a different mix",
  draft_goal: "Prepared a goal for you to review",
  draft_records: "Filled in the records form",
  navigate: "Asked to open a page",
  focus_element: "Asked to point at a control",
  select_view: "Asked for another view",
  show_scenario: "Asked to show the what-if in Explore",
  clear_scenario: "Asked to clear the what-if",
  get_strategy_result: "Read a finished test",
  compare_strategy_tests: "Compared two tests",
  show_strategy_test: "Asked to show a test",
  draft_strategy_test: "Prepared a test",
  get_paper_summary: "Read your practice account",
  check_practice_order: "Worked out a practice order",
  draft_practice_order: "Filled in a practice order",
};
const stepName = (name: string) => STEPS[name] ?? name.replaceAll("_", " ");

function Footer({ turn }: { turn: Answer }) {
  const [copied, setCopied] = useState(false);
  const calls = turn.agent?.calls ?? [];
  const steps = calls.length
    ? calls.map((call) => ({
        key: call.result_digest + call.name,
        name: call.name,
      }))
    : (turn.receipts ?? []).map((item) => ({ key: item.key, name: item.tool }));
  return (
    <div className="turn-foot">
      <details>
        <summary>{source(turn)}</summary>
        {steps.length > 0 && (
          <>
            <p>What Kosh did:</p>
            <ul>
              {steps.map((step) => (
                <li key={step.key}>{stepName(step.name)}</li>
              ))}
            </ul>
          </>
        )}
        <p>
          {time(turn.created_at)}, book revision {turn.book_revision}
          {turn.model &&
            `. Asked for ${turn.model}${turn.provider ? ` from ${turn.provider}` : ""}; ${turn.actual_model ? `the provider reported ${turn.actual_model}` : "the provider didn’t report which model answered"}`}
          .
        </p>
      </details>
      {turn.blocks.length > 0 && navigator.clipboard && (
        <button
          type="button"
          className="icon-button"
          aria-label={copied ? "Copied" : "Copy Kosh answer"}
          onClick={() =>
            void navigator.clipboard
              .writeText(turn.blocks.map((block) => block.text).join("\n\n"))
              .then(() => setCopied(true))
              .catch(() => undefined)
          }
        >
          {copied ? (
            <Check size={15} aria-hidden="true" />
          ) : (
            <Copy size={15} aria-hidden="true" />
          )}
        </button>
      )}
    </div>
  );
}

/** Permission is asked for one question, after Kosh has shown it can't answer it here. */
function Share({ turn, session }: { turn: Answer; session: Session }) {
  const [sure, setSure] = useState(false);
  if (session.hosted().state !== "ask") return null;
  return (
    <form
      className="card share"
      onSubmit={(event) => {
        event.preventDefault();
        void session.send(turn.question, true);
      }}
    >
      <label>
        <input
          type="checkbox"
          checked={sure}
          onChange={(event) => setSure(event.target.checked)}
        />
        <span>
          This question, the messages above and the facts it needs contain only
          fictional or public information.
        </span>
      </label>
      <button className="secondary" disabled={!sure}>
        Share this question and ask again
      </button>
    </form>
  );
}

/**
 * Kosh answered this without the model. The person can still ask for the model's own answer. The
 * free plan takes about one question a minute, so the button says when the next one can go.
 */
function AskModel({ turn, session }: { turn: Answer; session: Session }) {
  const { status, live } = useStore(session);
  const left = useCountdown(status?.next_question_at);
  if (session.hosted().state !== "on" || turn.actual_model || live) return null;
  const waited = turn.agent?.routing === "ai_waiting";
  return (
    <button
      type="button"
      className={waited ? "secondary" : "text-button"}
      disabled={left > 0}
      onClick={() => void session.send(turn.question, false, undefined, true)}
    >
      {left > 0 ? `Ask the AI in ${left} s` : "Ask the AI too"}
    </button>
  );
}

export function Turn({
  turn,
  latest,
  session,
}: {
  turn: Answer;
  latest: boolean;
  session: Session;
}) {
  const { ask } = useCardTools();
  const agent = turn.agent;
  const cards = (agent?.cards ?? []).map((card, index) => (
    <CardView key={index} card={card} live={latest} />
  ));
  // A hosted answer explains the results above it. A local one introduces the results below it.
  const first = agent?.routing === "hosted";
  const prose = turn.blocks.filter(
    (block) => !turn.warnings.includes(block.text),
  );
  return (
    <article className="turn" data-turn-id={turn.id}>
      <h3 className="said">
        <span className="sr-only">You asked: </span>
        {turn.question}
      </h3>
      <div className="reply">
        {agent?.read_as && (
          <p className="read-as">
            <span className="sr-only">Hosted AI </span>Read as “{agent.read_as}”
          </p>
        )}
        {first && cards}
        {agent ? (
          prose.map((block, index) => <Prose key={index}>{block.text}</Prose>)
        ) : (
          <Evidence turn={turn} prose={prose} />
        )}
        {!first && cards}
        <Acts intents={agent?.intents ?? []} session={session} />
        {agent && !!turn.citations.length && (
          <Evidence turn={turn} prose={[]} />
        )}
        {turn.warnings.map((warning) => (
          <p key={warning} className="card-note">
            {warning}
          </p>
        ))}
        <Proposals turn={turn} />
        {latest && agent?.routing === "ai_needs_consent" && (
          <Share turn={turn} session={session} />
        )}
        {latest && agent && <AskModel turn={turn} session={session} />}
        <Footer turn={turn} />
      </div>
      {latest && !!agent?.suggestions?.length && (
        <div className="suggestions">
          {agent.suggestions.map((item) => (
            <button
              key={item.ask}
              type="button"
              className="chip"
              onClick={() => ask(item.ask)}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </article>
  );
}

export function LiveTurn({ live, session }: { live: Live; session: Session }) {
  return (
    <article className="turn" data-turn-id={live.id} data-live>
      <h3 className="said">
        <span className="sr-only">You asked: </span>
        {live.question}
      </h3>
      <div className="reply">
        {live.cards.map((card, index) => (
          <CardView key={index} card={card} live={false} />
        ))}
        {live.phase === "uncertain" ? (
          <div className="notice">
            <p>
              Kosh can’t tell whether this answer arrived. Asking again could
              use your allowance twice.
            </p>
            <div className="actions">
              <button
                type="button"
                className="secondary"
                onClick={() => void session.recheck()}
              >
                <RotateCw size={15} aria-hidden="true" /> Check for the answer
              </button>
              <button
                type="button"
                className="text-button"
                onClick={() => void session.stop()}
              >
                Stop this request
              </button>
            </div>
          </div>
        ) : (
          <p className="activity">
            <LoaderCircle className="spin" size={15} aria-hidden="true" />
            {live.label}
          </p>
        )}
      </div>
    </article>
  );
}
