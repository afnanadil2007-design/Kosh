import { useStore } from "../app/store";
import { workspace, type ExploreMode } from "../app/workspace";
import type { PageContext, Plan, State } from "../shared/types";
import { Segmented } from "../ui/Segmented";
import { GoalMode } from "./GoalMode";
import { MixMode } from "./MixMode";
import { PriceMode } from "./PriceMode";
import { SavedWhatIfs } from "./SavedWhatIfs";

const modes = [
  ["price", "Price change"],
  ["mix", "Mix"],
  ["goal", "Goal path"],
] as const;
const about: Record<ExploreMode, string> = {
  price: "Move a price and see what it does to everything you have.",
  mix: "Compare your current split with a different one of the same size.",
  goal: "Change what you add, when you need it or the growth you assume.",
};

/**
 * Three kinds of what-if. They live in the shared workspace, so the assistant can open, change and clear exactly what is on screen here.
 */
export function Explore({
  state,
  refresh,
  onAsk,
  onRevise,
}: {
  state: State;
  refresh: () => Promise<void>;
  onAsk: (context: PageContext, question?: string) => void;
  onRevise: (plan: Plan) => void;
}) {
  const { preview, explore: mode } = useStore(workspace);
  return (
    <div className="explore">
      <header className="explore-head">
        <Segmented
          label="What to change"
          options={modes}
          value={mode}
          onChange={(next) => workspace.explore(next)}
        />
        <p className="muted">{about[mode]}</p>
      </header>
      {mode === "price" && (
        <PriceMode
          state={state}
          moves={preview?.kind === "price" ? preview.moves : {}}
          onChange={(moves) =>
            workspace.preview(
              Object.keys(moves).length ? { kind: "price", moves } : null,
            )
          }
        />
      )}
      {mode === "mix" && (
        <MixMode
          state={state}
          weights={preview?.kind === "mix" ? preview.weights : null}
          onChange={(weights) =>
            workspace.preview(weights && { kind: "mix", weights })
          }
          refresh={refresh}
          onAsk={onAsk}
        />
      )}
      {mode === "goal" && (
        <GoalMode
          state={state}
          inputs={preview?.kind === "goal" ? preview : null}
          onChange={(next) => workspace.preview(next)}
          refresh={refresh}
          onAsk={onAsk}
          onRevise={onRevise}
        />
      )}
      <SavedWhatIfs state={state} onAsk={onAsk} />
    </div>
  );
}
