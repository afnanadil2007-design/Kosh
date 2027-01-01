/** The Kosh mark: a K whose stem splits into two beams, one recorded and one projected. */
export function Mark({ size = 24 }: { size?: number }) {
  return (
    <svg
      className="mark"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      strokeWidth="2.6"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M6 4v16" stroke="currentColor" />
      <path d="M18.5 4.5 11 12" stroke="var(--accent)" />
      <path d="m11 12 7.5 7.5" stroke="var(--plan)" />
    </svg>
  );
}
