import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  type PointerEvent,
} from "react";
import { day, inr, percent } from "./format";

type Point = { date: string; scenario: string; contributions?: string };
type Tone = "accent" | "plan" | "neg";

const LEFT = 58;
const RIGHT = 14;
const TOP = 16;
const PLOT = 190;
const BOTTOM = TOP + PLOT;
const HEIGHT = BOTTOM + 30;

const compact = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  notation: "compact",
  minimumFractionDigits: 0,
  maximumFractionDigits: 1,
});

/** Round bounds for an axis. Unless it is drawn from its data alone, zero stays in view. */
function bounds(values: number[], fromData: boolean, least: number) {
  const high = Math.max(...values, fromData ? -Infinity : least);
  const low = fromData ? Math.min(...values) : Math.min(0, ...values);
  const range = Math.max(high - low, Math.abs(high) / 100, 0.01);
  const step = 10 ** Math.floor(Math.log10(range)) / 2;
  return [
    Math.floor(low / step) * step,
    Math.ceil(high / step) * step,
  ] as const;
}

function useWidth(drawn: boolean) {
  const ref = useRef<HTMLElement>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    if (!ref.current) return;
    const size = new ResizeObserver(([entry]) =>
      setWidth(Math.max(260, entry?.contentRect.width ?? 640)),
    );
    size.observe(ref.current);
    return () => size.disconnect();
  }, [drawn]);
  return { ref, width };
}

export function PathChart({
  points,
  target,
  onSelect,
  title = "Your goal path",
  comparison = [],
  comparisonLabel = "Comparison",
  primaryLabel = "Goal path",
  selectedDate,
  unit = "INR",
  boundaryDate,
  fillDates,
  tone = unit === "%" ? "neg" : "plan",
  against,
}: {
  points: Point[];
  target?: string;
  comparison?: { date: string; scenario: string }[];
  comparisonLabel?: string;
  primaryLabel?: string;
  onSelect?: (date: string) => void;
  title?: string;
  selectedDate?: string;
  unit?: "INR" | "%";
  boundaryDate?: string;
  fillDates?: readonly string[];
  /** Indigo marks what is worked out, as it does everywhere else. */
  tone?: Tone;
  /** Draws the comparison in grey when it is a yardstick, not a saved plan. */
  against?: "neutral";
}) {
  const id = useId();
  const { ref, width } = useWidth(points.length > 0);
  const [pinned, setPinned] = useState<number | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  const press = useRef<{ id: number; x: number; y: number; scroll: boolean }>(
    null,
  );
  const times = useMemo(
    () => points.map((point) => Date.parse(point.date)),
    [points],
  );
  const compared = useMemo(
    () => new Map(comparison.map((point) => [point.date, point.scenario])),
    [comparison],
  );
  if (!points.length)
    return (
      <p className="muted">
        A path needs a future date and a price for every assigned holding.
      </p>
    );

  const last = points.length - 1;
  const controlled = points.findIndex((point) => point.date === selectedDate);
  const chosen =
    selectedDate === undefined ? pinned : controlled < 0 ? null : controlled;
  const index = Math.min(hover ?? chosen ?? last, last);
  const shown = points[index]!;
  const additions = points.some((point) => point.contributions !== undefined);
  const overlap =
    additions &&
    points.every((point) => point.scenario === point.contributions);
  const fills = new Set(fillDates);
  const boundary = points.findIndex((point) => point.date === boundaryDate);
  const format = (value: string | undefined) =>
    unit === "%" ? percent(value) : inr(value);

  const [low, high] = bounds(
    [
      ...(target ? [Number(target)] : []),
      ...points.flatMap((point) =>
        point.contributions === undefined
          ? [Number(point.scenario)]
          : [Number(point.scenario), Number(point.contributions)],
      ),
      ...comparison.map((point) => Number(point.scenario)),
    ],
    unit === "INR" && !target && !additions,
    unit === "%" ? 0 : 1,
  );
  const start = times[0]!;
  const span = Math.max(1, times[last]! - start);
  const x = (at: number) =>
    LEFT + ((times[at]! - start) / span) * (width - LEFT - RIGHT);
  const y = (value: string) =>
    BOTTOM - ((Number(value) - low) / (high - low || 1)) * PLOT;
  const line = (value: (point: Point) => string | undefined) => {
    let drawing = false;
    return points
      .map((point, at) => {
        const amount = value(point);
        if (amount === undefined) {
          drawing = false;
          return "";
        }
        const command = drawing ? "L" : "M";
        drawing = true;
        return `${command}${x(at).toFixed(1)},${y(amount).toFixed(1)}`;
      })
      .join("");
  };
  const main = line((point) => point.scenario);
  // A fall hangs down from zero. Everything else stands on the axis.
  const base = unit === "%" ? y("0") : BOTTOM;

  function select(at: number) {
    setHover(null);
    setPinned(at);
    onSelect?.(points[at]!.date);
  }
  function under(event: PointerEvent<SVGSVGElement>) {
    const box = event.currentTarget.getBoundingClientRect();
    const position = ((event.clientX - box.left) / box.width) * width;
    const at = start + ((position - LEFT) / (width - LEFT - RIGHT)) * span;
    let nearest = 0;
    for (let i = 1; i <= last; i += 1)
      if (Math.abs(times[i]! - at) < Math.abs(times[nearest]! - at))
        nearest = i;
    return nearest;
  }

  const legend = [
    { name: primaryLabel, kind: "main", show: true },
    { name: comparisonLabel, kind: "compared", show: comparison.length > 0 },
    { name: "Before growth", kind: "additions", show: additions && !overlap },
    { name: `Target ${inr(target)}`, kind: "target", show: !!target },
    { name: "Simulated trade", kind: "fill", show: fills.size > 0 },
  ].filter((item) => item.show);

  return (
    <figure className="path" ref={ref} data-tone={tone} data-against={against}>
      <figcaption id={id}>{title}</figcaption>
      <p className="chart-readout">
        <span>{day(shown.date)}</span>
        <strong>{format(shown.scenario)}</strong>
        {compared.has(shown.date) && (
          <span>
            {comparisonLabel} {format(compared.get(shown.date))}
          </span>
        )}
        {shown.contributions && !overlap && (
          <span>Before growth {inr(shown.contributions)}</span>
        )}
        {fills.has(shown.date) && <span>Simulated trade</span>}
      </p>
      <svg
        viewBox={`0 0 ${width} ${HEIGHT}`}
        role="group"
        aria-labelledby={id}
        aria-describedby={`${id}-keys`}
        tabIndex={0}
        onPointerDown={(event) => {
          if (!event.isPrimary || event.button !== 0) return;
          press.current = {
            id: event.pointerId,
            x: event.clientX,
            y: event.clientY,
            scroll: false,
          };
          event.currentTarget.setPointerCapture(event.pointerId);
        }}
        onPointerMove={(event) => {
          if (!event.isPrimary) return;
          const start = press.current;
          if (!start) {
            if (event.pointerType === "mouse") setHover(under(event));
            return;
          }
          const dx = Math.abs(event.clientX - start.x);
          const dy = Math.abs(event.clientY - start.y);
          // A vertical swipe is scrolling the page, not choosing a date.
          if (event.pointerType !== "mouse" && dy > 6 && dy > dx)
            start.scroll = true;
          if (!start.scroll) setHover(under(event));
        }}
        onPointerUp={(event) => {
          const start = press.current;
          press.current = null;
          if (start?.id !== event.pointerId) return;
          setHover(null);
          if (!start.scroll) select(under(event));
        }}
        onPointerCancel={() => {
          press.current = null;
          setHover(null);
        }}
        onPointerLeave={() => {
          if (!press.current) setHover(null);
        }}
        onKeyDown={(event) => {
          const next = {
            Home: 0,
            End: last,
            ArrowLeft: Math.max(0, index - 1),
            ArrowRight: Math.min(last, index + 1),
          }[event.key];
          if (next === undefined) return;
          event.preventDefault();
          select(next);
        }}
      >
        {[0, 0.5, 1].map((part) => {
          const value = low + (high - low) * part;
          return (
            <g key={part} className="chart-grid">
              <line
                x1={LEFT}
                x2={width - RIGHT}
                y1={BOTTOM - part * PLOT}
                y2={BOTTOM - part * PLOT}
              />
              <text x={LEFT - 8} y={BOTTOM - part * PLOT + 4} textAnchor="end">
                {unit === "%" ? percent(String(value)) : compact.format(value)}
              </text>
            </g>
          );
        })}
        <text className="chart-day" x={LEFT} y={HEIGHT - 8}>
          {day(points[0]!.date)}
        </text>
        <text
          className="chart-day"
          x={width - RIGHT}
          y={HEIGHT - 8}
          textAnchor="end"
        >
          {day(points[last]!.date)}
        </text>
        {boundary > 0 && (
          <line
            className="chart-boundary"
            x1={x(boundary)}
            x2={x(boundary)}
            y1={TOP}
            y2={BOTTOM}
          />
        )}
        {target && (
          <line
            className="chart-target"
            x1={LEFT}
            x2={width - RIGHT}
            y1={y(target)}
            y2={y(target)}
          />
        )}
        {/* Shading only where zero is on the axis, or it would exaggerate a change. */}
        {low <= 0 && (
          <path
            className="chart-area"
            d={`${main}L${x(last)},${base}L${x(0)},${base}Z`}
          />
        )}
        {additions && !overlap && (
          <path
            className="chart-additions"
            d={line((point) => point.contributions)}
          />
        )}
        {comparison.length > 0 && (
          <path
            className="chart-compared"
            d={line((point) => compared.get(point.date))}
          />
        )}
        <path className="chart-main" d={main} />
        {fills.size > 0 && (
          <path
            className="chart-fills"
            d={points
              .map((point, at) =>
                fills.has(point.date) ? `M${x(at)},${BOTTOM + 3}v6` : "",
              )
              .join("")}
          />
        )}
        <line
          className="chart-cursor"
          x1={x(index)}
          x2={x(index)}
          y1={TOP}
          y2={BOTTOM}
        />
        <circle
          className="chart-dot"
          cx={x(index)}
          cy={y(shown.scenario)}
          r="5"
        />
      </svg>
      <span id={`${id}-keys`} className="sr-only">
        Use the arrow keys, Home or End to choose a date.
      </span>
      {(legend.length > 1 || boundary > 0) && (
        <ul className="chart-legend">
          {legend.map((item) => (
            <li key={item.kind} data-key={item.kind}>
              {item.name}
            </li>
          ))}
          {boundary > 0 && (
            <li data-key="boundary">Final check from {day(boundaryDate)}</li>
          )}
        </ul>
      )}
      <details>
        <summary>Read values as a table</summary>
        <div
          className="table-wrap"
          tabIndex={0}
          role="region"
          aria-label={title}
        >
          <table>
            <thead>
              <tr>
                <th scope="col">Date</th>
                <th scope="col" className="num">
                  {primaryLabel}
                </th>
                {comparison.length > 0 && (
                  <th scope="col" className="num">
                    {comparisonLabel}
                  </th>
                )}
                {additions && !overlap && (
                  <th scope="col" className="num">
                    Before growth
                  </th>
                )}
                {fills.size > 0 && <th scope="col">Simulated trade</th>}
              </tr>
            </thead>
            <tbody>
              {points.map((point) => (
                <tr key={point.date}>
                  <th scope="row">{day(point.date)}</th>
                  <td className="num">{format(point.scenario)}</td>
                  {comparison.length > 0 && (
                    <td className="num">{format(compared.get(point.date))}</td>
                  )}
                  {additions && !overlap && (
                    <td className="num">{inr(point.contributions)}</td>
                  )}
                  {fills.size > 0 && (
                    <td>{fills.has(point.date) ? "Yes" : "No"}</td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </figure>
  );
}
