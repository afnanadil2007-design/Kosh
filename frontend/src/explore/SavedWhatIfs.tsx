import { workspace } from "../app/workspace";
import type { PageContext, State } from "../shared/types";
import { day, inrWhole } from "../ui/format";

export function SavedWhatIfs({
  state,
  onAsk,
}: {
  state: State;
  onAsk: (context: PageContext, question?: string) => void;
}) {
  if (!state.scenarios.length) return null;
  return (
    <section className="panel" aria-labelledby="saved-what-ifs">
      <h2 id="saved-what-ifs">Saved what-ifs</h2>
      <ul className="rows saved-list">
        {state.scenarios.map((item) => {
          const end = item.result.calculation?.scenario_value;
          return (
            <li key={item.id}>
              <div>
                <strong>{item.name}</strong>
                <p className="muted small">
                  {end == null
                    ? "A different split of the same total"
                    : `${inrWhole(end)} by ${day(item.plan.target_date)}, adding ${inrWhole(item.plan.monthly)} a month`}
                </p>
              </div>
              <div className="actions">
                {end != null && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() =>
                      workspace.preview({
                        kind: "goal",
                        monthly: item.plan.monthly,
                        target_date: item.plan.target_date,
                        annual_return: item.plan.annual_return,
                      })
                    }
                  >
                    Open
                  </button>
                )}
                <button
                  type="button"
                  className="text-button"
                  onClick={() =>
                    onAsk(
                      { scenario_id: item.id },
                      "What changes in this scenario?",
                    )
                  }
                >
                  Ask about it
                </button>
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
