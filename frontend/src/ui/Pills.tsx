import { useId, type ReactNode } from "react";

/** One short choice on a line of its own: the question on the left, its answers on the right. */
export function Pills<T extends string>({
  legend,
  hint,
  value,
  options,
  onChange,
  children,
}: {
  legend: string;
  hint?: string;
  value: T;
  options: readonly (readonly [T, string])[];
  onChange: (value: T) => void;
  /** A follow-up field that only some answers need. */
  children?: ReactNode;
}) {
  const id = useId();
  return (
    <fieldset className="pills" aria-describedby={hint && `${id}-hint`}>
      <legend>{legend}</legend>
      {hint && <p id={`${id}-hint`}>{hint}</p>}
      <div className="pill-row">
        {options.map(([key, name]) => (
          <label key={key}>
            <input
              type="radio"
              name={id}
              value={key}
              checked={key === value}
              onChange={() => onChange(key)}
            />
            {name}
          </label>
        ))}
      </div>
      {children}
    </fieldset>
  );
}
