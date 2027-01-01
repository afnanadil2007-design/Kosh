import { toneOf, type Connection } from "../app/connections";
import { day, time } from "./format";

/** A dot and words. The words alone are enough to know the state. */
export function StatusLabel({ connection }: { connection: Connection }) {
  return (
    <span className="status-label">
      <span
        className="status-dot"
        data-tone={toneOf(connection.state)}
        aria-hidden="true"
      />
      {connection.label}
    </span>
  );
}

/** What the state means, what to do about it, and when this computer last sent a request. */
export function StatusDetail({ connection }: { connection: Connection }) {
  const { detail, next_step, last_used_at } = connection;
  return (
    <div className="stack-s">
      <p role="status">{detail}</p>
      {next_step && <p className="small">{next_step}</p>}
      {last_used_at && (
        <p className="muted small">
          Last request {day(last_used_at)}, {time(last_used_at)}.
        </p>
      )}
    </div>
  );
}
