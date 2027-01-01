const STEPS = [
  [
    "Run a strategy test",
    "It gives practice a set of prices, all from the last day of the test.",
  ],
  [
    "Start with pretend cash",
    "The account is kept apart from your book. Nothing you do in it reaches your records.",
  ],
  [
    "Place an order",
    "You see the price, the fee and the cash left before you agree, then follow it until it settles.",
  ],
] as const;

/** Where someone is on the way to a first practice order. */
export function Path({ ready }: { ready: boolean }) {
  const at = ready ? 1 : 0;
  return (
    <ol className="practice-path" aria-label="Getting to your first order">
      {STEPS.map(([title, detail], index) => (
        <li
          key={title}
          data-done={index < at}
          aria-current={index === at ? "step" : undefined}
        >
          <strong>{title}</strong>
          <p className="muted small">{detail}</p>
        </li>
      ))}
    </ol>
  );
}
