import type { ReactNode } from "react";

/** What happens next, in order. It fills the place a result will take. */
export function Steps({
  title,
  steps,
}: {
  title: string;
  steps: readonly (readonly [name: string, text: ReactNode])[];
}) {
  return (
    <section className="panel steps" aria-label={title}>
      <h2>{title}</h2>
      <ol>
        {steps.map(([name, text]) => (
          <li key={name}>
            <strong>{name}</strong>
            <p>{text}</p>
          </li>
        ))}
      </ol>
    </section>
  );
}
