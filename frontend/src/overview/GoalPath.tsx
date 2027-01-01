import { inrWhole, month } from "../ui/format";

const HEIGHT = 100;

/**
 * The saved plan drawn from the server's own points, up to the target. It is a picture of the
 * sentence above it, so it is hidden from screen readers. Explore has the chart that can be read.
 */
export function GoalPath({
  points,
  target,
  end,
  date,
}: {
  points: { date: string; scenario: string }[];
  target: string;
  end: string;
  date: string;
}) {
  if (points.length < 2) return null;
  const top = Math.max(Number(target), Number(end)) * 1.12 || 1;
  const times = points.map((point) => Date.parse(point.date));
  const start = times[0]!;
  const span = times.at(-1)! - start || 1;
  const y = (value: string) => HEIGHT - (Number(value) / top) * HEIGHT;
  const line = points
    .map(
      (point, at) =>
        `${at ? "L" : "M"}${(((times[at]! - start) / span) * 100).toFixed(2)},${y(point.scenario).toFixed(2)}`,
    )
    .join("");
  const short = Number(end) < Number(target);
  return (
    <div className="goal-path" aria-hidden="true">
      <div className="goal-plot">
        <svg viewBox={`0 0 100 ${HEIGHT}`} preserveAspectRatio="none">
          <path className="goal-area" d={`${line}V${HEIGHT}H0Z`} />
          <path className="goal-line" d={line} />
        </svg>
        <span className="goal-target" style={{ top: `${y(target)}%` }}>
          <b>Target {inrWhole(target)}</b>
        </span>
        {short && (
          <span
            className="goal-gap"
            style={{ top: `${y(target)}%`, height: `${y(end) - y(target)}%` }}
          />
        )}
        <i style={{ top: `${y(points[0]!.scenario)}%`, left: 0 }} />
        <i className="end" style={{ top: `${y(end)}%`, left: "100%" }} />
      </div>
      <p>
        <span>Today</span>
        <span>{month(date)}</span>
      </p>
    </div>
  );
}
