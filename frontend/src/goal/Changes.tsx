import type { Change } from "./plan";

/** The approved plan beside the new one, showing only what differs. */
export function Changes({ rows }: { rows: Change[] }) {
  return (
    <section className="stack-s" aria-labelledby="changes">
      <h3 id="changes">What changes</h3>
      {rows.length ? (
        <>
          <table>
            <thead>
              <tr>
                <th scope="col">
                  <span className="sr-only">Part of the plan</span>
                </th>
                <th scope="col" className="num">
                  Now
                </th>
                <th scope="col" className="num">
                  New plan
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.label}>
                  <th scope="row">{row.label}</th>
                  <td className="num muted">{row.now}</td>
                  <td className="num">
                    <strong>{row.next}</strong>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className="muted small">
            The plan you have now stays in your history.
          </p>
        </>
      ) : (
        <p className="muted">Nothing yet. This is the plan you have now.</p>
      )}
    </section>
  );
}
