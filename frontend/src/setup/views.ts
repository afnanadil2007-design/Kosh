/** Every screen of setup, with the step the server must have reached before it can open. */
const STEP = {
  welcome: 0,
  you: 1,
  records: 1,
  seen: 2,
  purpose: 3,
  preferences: 4,
  check: 5,
  goal: 5,
} as const;
export type View = keyof typeof STEP;

export const stepOf = (view: View): number => STEP[view];
export const STAGES: readonly (readonly [string, readonly View[]])[] = [
  ["You", ["you"]],
  ["Records", ["records", "seen"]],
  ["Purpose", ["purpose"]],
  ["Preferences", ["preferences"]],
  ["Check", ["check", "goal"]],
];

const PREFIX = "#setup/";
const depth = () => Number(history.state?.setup ?? 0);

/** The screen the address names, or the furthest one reached if it can't open yet. */
export function viewAt(step: number): View {
  const name = location.hash.replace(PREFIX, "");
  if (Object.hasOwn(STEP, name) && stepOf(name as View) <= step)
    return name as View;
  return (
    (["welcome", "you", "seen", "purpose", "preferences", "check"] as const)[
      step
    ] ?? "welcome"
  );
}

/** Each screen is a step in the browser's history, so its Back button works during setup. */
export function visit(view: View) {
  history.pushState({ setup: depth() + 1 }, "", PREFIX + view);
}

/** Leaves no setup screens behind, so Back from the finished book doesn't step through them. */
export async function leave() {
  const steps = depth();
  if (steps)
    await new Promise<void>((done) => {
      window.addEventListener("popstate", () => done(), { once: true });
      history.go(-steps);
    });
  history.replaceState(null, "", "#overview");
}
