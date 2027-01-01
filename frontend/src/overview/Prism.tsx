import { useId, type CSSProperties } from "react";
import type { Part } from "../ui/Strip";

/** The height of one row beside it, in pixels. The list in pages.css uses the same number. */
export const ROW = 64;
const WIDTH = 100;

/**
 * One beam, the whole recorded value, splits into a band for each holding. A band is as thick as
 * its share at both ends, and lands on its own row. The rows carry the names and figures.
 */
export function Prism({
  parts,
  scale,
  selected,
  onSelect,
}: {
  /** In the order of the rows. A part without a size has no band. */
  parts: Part[];
  scale: number;
  selected?: string | null;
  onSelect: (id: string) => void;
}) {
  const id = useId();
  const height = parts.length * ROW;
  // Thick enough to read, and never so thick that a band outgrows its row.
  const most = Math.max(...parts.map((part) => part.size), 1) / (scale || 1);
  const beam = Math.min(height * 0.86, (ROW - 10) / most, 220);
  let from = (height - beam) / 2;
  const bands = parts.map((part, row) => {
    const thick = (part.size / (scale || 1)) * beam;
    const top = from;
    from += thick;
    const landing = row * ROW + ROW / 2 - thick / 2;
    const bend = (a: number, b: number) =>
      `C${WIDTH * 0.42},${a} ${WIDTH * 0.52},${b} ${WIDTH},${b}`;
    return {
      ...part,
      thick,
      landing,
      d: `M0,${top}${bend(top, landing)}V${landing + thick}C${WIDTH * 0.52},${landing + thick} ${WIDTH * 0.42},${top + thick} 0,${top + thick}Z`,
    };
  });
  return (
    <div className="prism" aria-hidden="true" style={{ height }}>
      <span
        className="prism-beam"
        style={{ top: (height - beam) / 2, height: beam }}
      />
      <svg viewBox={`0 0 ${WIDTH} ${height}`} preserveAspectRatio="none">
        <defs>
          {bands.map((band, row) => (
            <linearGradient key={band.id} id={`${id}-${row}`}>
              <stop offset="0" stopColor={band.colour} stopOpacity="0.28" />
              <stop offset="0.45" stopColor={band.colour} stopOpacity="0.5" />
              <stop offset="1" stopColor={band.colour} stopOpacity="0.95" />
            </linearGradient>
          ))}
        </defs>
        {bands
          .filter((band) => band.size > 0)
          .map((band) => (
            <path
              key={band.id}
              d={band.d}
              data-dim={!!selected && selected !== band.id}
              style={
                {
                  d: `path("${band.d}")`,
                  fill: `url(#${id}-${bands.indexOf(band)})`,
                } as CSSProperties
              }
              onClick={() => onSelect(band.id)}
            >
              <title>{band.label}</title>
            </path>
          ))}
      </svg>
      {bands
        .filter((band) => band.size > 0)
        .map((band) => (
          <i
            key={band.id}
            data-dim={!!selected && selected !== band.id}
            style={{
              top: band.landing,
              height: Math.max(band.thick, 3),
              background: band.colour,
            }}
          />
        ))}
    </div>
  );
}
