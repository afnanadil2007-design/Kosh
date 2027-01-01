import { lazy, Suspense, useEffect, useState } from "react";
import { workspace } from "../app/workspace";
import { dataStatus, request } from "../shared/api";
import type { Answer } from "../shared/types";
import { Modal } from "../shared/controls";
import { decodeView, testFor, type View } from "./views";
import { day, inr, percent } from "../ui/format";
import { Prose } from "../ui/text";
import { CardView } from "./cards";
import { useCardTools } from "./tools";

const RuleForm = lazy(() =>
  import("../studio/RuleForm").then((m) => ({ default: m.RuleForm })),
);

function safeLink(value: string | null | undefined) {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password
      ? url.href
      : null;
  } catch {
    return null;
  }
}

function useCheckedView(turn: Answer) {
  const { state } = useCardTools();
  const [checked, setChecked] = useState<{ turn: Answer; view: View | null }>();
  useEffect(() => {
    if (!turn.view) return;
    let active = true;
    void decodeView(turn, state)
      .catch(() => null)
      .then((view) => {
        if (active) setChecked({ turn, view });
      });
    return () => {
      active = false;
    };
  }, [turn, state]);
  return checked?.turn === turn ? checked.view : undefined;
}

export function Evidence({
  turn,
  prose,
}: {
  turn: Answer;
  prose: Answer["blocks"];
}) {
  const { state } = useCardTools();
  const view = useCheckedView(turn);
  const report = view?.kind === "strategy" ? testFor(state, view) : null;
  const figures = turn.tools.flatMap((tool) => tool.figures ?? []);
  const number = (id: string) =>
    turn.citations.findIndex((source) => source.passage_id === id) + 1;
  const target = (index: number) => `source-${turn.id}-${index}`;
  return (
    <>
      {prose.map((block, index) => (
        <div key={index} className="evidence-block">
          <Prose>{block.text}</Prose>
          {block.citation_ids?.map((id) =>
            number(id) ? (
              <button
                key={id}
                type="button"
                className="citation"
                aria-label={`Read source ${number(id)}: ${turn.citations[number(id) - 1]!.title}`}
                onClick={() => {
                  const element = document.getElementById(target(number(id)));
                  if (!(element instanceof HTMLDetailsElement)) return;
                  element.open = true;
                  element.querySelector("summary")?.focus();
                }}
              >
                {number(id)}
              </button>
            ) : null,
          )}
        </div>
      ))}
      {view?.kind === "strategy" && report && (
        <CardView
          card={{
            kind: "strategy",
            run: view.result_id,
            line: view.family,
            about: "result",
            report,
          }}
          live={false}
        />
      )}
      {turn.view && view === null && (
        <p className="card-note">
          The chart is hidden because your book has changed since. Ask again to
          see the latest figures.
        </p>
      )}
      {turn.citations.length > 0 && (
        <div className="sources" role="group" aria-label="Sources">
          {turn.citations.map((source, index) => {
            const href = safeLink(source.source_url);
            return (
              <details key={source.passage_id} id={target(index + 1)}>
                <summary>
                  {index + 1}. {source.title}{" "}
                  <small>{day(source.published)}</small>
                </summary>
                <blockquote>{source.text}</blockquote>
                <p className="card-note">
                  {source.publisher && `${source.publisher}. `}
                  {source.rights}. {source.locator}.
                </p>
                {href && (
                  <a href={href} target="_blank" rel="noreferrer">
                    Open the source
                  </a>
                )}
              </details>
            );
          })}
        </div>
      )}
      {figures.length > 0 && (
        <details className="figures">
          <summary>Figures behind this answer</summary>
          <dl className="card-facts">
            {figures.map((figure) => (
              <div key={figure.ref}>
                <dt>
                  {figure.label}
                  <small>
                    {figure.category === "scenario_assumption"
                      ? "What if"
                      : figure.category === "computed_result"
                        ? "Calculated"
                        : dataStatus(figure.status)}
                    , {day(figure.as_of)}
                  </small>
                </dt>
                <dd>
                  {figure.unit === "INR"
                    ? inr(figure.value)
                    : figure.unit === "%"
                      ? percent(figure.value)
                      : `${figure.value ?? "Unknown"} ${figure.unit}`}
                </dd>
              </div>
            ))}
          </dl>
        </details>
      )}
    </>
  );
}

/** Suggested changes to saved records. Each opens a review and saves nothing by itself. */
export function Proposals({ turn }: { turn: Answer }) {
  const { state, revise } = useCardTools();
  const [rules, setRules] = useState(false);
  const [error, setError] = useState("");
  const { profile_proposal, goal_proposal, strategy_proposal } = turn;
  if (!profile_proposal && !goal_proposal && !strategy_proposal) return null;
  return (
    <div className="actions">
      {profile_proposal && (
        <button
          type="button"
          className="secondary"
          onClick={() =>
            void request("/memory/proposals", {
              expected_revision: state.setup.revision,
              profile: profile_proposal,
            })
              .then(() => workspace.go("profile"))
              .catch((cause: Error) => setError(cause.message))
          }
        >
          Review these preferences
        </button>
      )}
      {goal_proposal && (
        <button
          type="button"
          className="secondary"
          onClick={() => {
            const { annual_return, ...change } = goal_proposal;
            // Without a stated rate, the review keeps the one already in the plan.
            revise(
              annual_return == null ? change : { ...change, annual_return },
            );
          }}
        >
          Review this goal
        </button>
      )}
      {strategy_proposal && (
        <button
          type="button"
          className="secondary"
          onClick={() => setRules(true)}
        >
          Review this strategy
        </button>
      )}
      {error && <p className="notice error">{error}</p>}
      {rules && strategy_proposal && (
        <Modal title="Review these rules" onClose={() => setRules(false)}>
          <Suspense fallback={<p role="status">Loading the rule…</p>}>
            <RuleForm
              definition={strategy_proposal}
              onConfirm={({ id }) => {
                setRules(false);
                workspace.set({ test: { ...workspace.get().test, rule: id } });
                workspace.go("lab");
              }}
            />
          </Suspense>
        </Modal>
      )}
    </div>
  );
}
