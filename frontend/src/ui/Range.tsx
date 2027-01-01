import type { ComponentProps, CSSProperties } from "react";

/** A slider that fills from the value meaning “no change”, which is not always its left edge. */
export function Range({
  min,
  max,
  value,
  origin = min,
  ...props
}: Omit<ComponentProps<"input">, "type" | "min" | "max" | "value"> & {
  min: number;
  max: number;
  value: number;
  origin?: number;
}) {
  const at = (point: number) =>
    (Math.min(max, Math.max(min, point)) - min) / (max - min);
  const style = {
    "--from": Math.min(at(origin), at(value)),
    "--to": Math.max(at(origin), at(value)),
    "--origin": at(origin),
  } as CSSProperties;
  return (
    <input
      {...props}
      type="range"
      min={min}
      max={max}
      value={value}
      style={style}
      data-centred={origin > min}
    />
  );
}
