import type { WorkspaceResult } from "../app/workspace";
import type { LineReport, State } from "../shared/types";

export type LineId = LineReport["line"];

/** The test, line and day on screen: what the person picked, or the latest finished test. */
export function onScreen(state: State, picked: WorkspaceResult | null) {
  const finished = state.runs.filter((run) => run.report);
  const run = finished.find((item) => item.id === picked?.run) ?? finished[0];
  if (!run?.report) return null;
  const { report } = run;
  const wanted = picked?.run === run.id ? picked : null;
  const line =
    report.lines.find((item) => item.line === wanted?.line) ?? report.lines[0]!;
  return {
    run: run.id,
    report,
    line,
    date: wanted?.date ?? report.end,
    // A line that never fell, or an old test without daily falls, has nothing to draw.
    falls: !!wanted?.falls && !!line.fall.low,
  };
}
export type Shown = NonNullable<ReturnType<typeof onScreen>>;
