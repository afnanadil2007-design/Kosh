import type { PriceMove } from "../assistant/usePriceMove";
import { day, inr, moved, signed } from "./format";

type Part = { kind: "rest" | "now" | "after" | "lost"; size: number };

function Bar({
  label,
  change,
  total,
  parts,
}: {
  label: string;
  change?: string;
  total: string;
  parts: Part[];
}) {
  return (
    <div className="move-bar">
      <span>
        {label}
        {change && <strong className="num">{change}</strong>}
      </span>
      <span className="move-track" aria-hidden="true">
        {parts
          .filter((part) => part.size > 0)
          .map((part) => (
            <span
              key={part.kind}
              data-part={part.kind}
              style={{ width: `${part.size * 100}%` }}
            />
          ))}
      </span>
      <strong className="num">{total}</strong>
    </div>
  );
}

const changed = (item: PriceMove) =>
  item.rows.filter((row) => Number(row.percent) !== 0);

/**
 * The recorded total above one or two what-ifs. All bars share a scale, so the hatched part is
 * the real size of a loss. Sizes are for drawing only: every figure shown comes from the server.
 */
export function MoveBars({ cases }: { cases: PriceMove[] }) {
  const [first] = cases;
  if (!first) return null;
  const sum = (item: PriceMove, key: "before" | "after") =>
    changed(item).reduce((total, row) => total + Number(row[key] ?? 0), 0);
  const before = Number(first.total_before);
  const scale =
    Math.max(before, ...cases.map((item) => Number(item.total_after))) || 1;
  const rest = Math.max(0, before - sum(first, "before")) / scale;
  return (
    <div className="move-bars">
      <Bar
        label={`Recorded, ${day(changed(first)[0]?.as_of ?? first.as_of)}`}
        total={inr(first.total_before)}
        parts={[
          { kind: "rest", size: rest },
          { kind: "now", size: sum(first, "before") / scale },
        ]}
      />
      {cases.map((item) => {
        const [only, ...others] = changed(item);
        return (
          <Bar
            key={item.id}
            label={
              only && !others.length
                ? `If it ${moved(only.percent)}`
                : "What if"
            }
            change={cases.length > 1 ? signed(item.change) : undefined}
            total={inr(item.total_after)}
            parts={[
              { kind: "rest", size: rest },
              { kind: "after", size: sum(item, "after") / scale },
              {
                kind: "lost",
                size: Math.max(0, before - Number(item.total_after)) / scale,
              },
            ]}
          />
        );
      })}
    </div>
  );
}
