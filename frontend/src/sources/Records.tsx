import { useState } from "react";
import type { Source, State } from "../shared/types";
import { day } from "../ui/format";
import {
  cell,
  columnsFor,
  count,
  describe,
  effect,
  span,
} from "./observations";

const FIRST = 8;

/** The records in one import, exactly as the file or the person gave them. */
export function Records({
  state,
  source,
  effects = false,
}: {
  state: State;
  source: Source;
  /** Says what saving each balance would do to the ones already in the book. */
  effects?: boolean;
}) {
  const [all, setAll] = useState(false);
  const rows = source.observations;
  const columns = columnsFor(rows);
  const together = span(rows);
  const mixed = together.includes(" to ");
  return (
    <div className="stack-s">
      <div
        className="table-wrap"
        role="region"
        aria-label={`Records in ${source.source_id}`}
        tabIndex={0}
      >
        <table role="table" className="records">
          <caption>
            {count(rows.length, "record")}, {together}
          </caption>
          <thead>
            <tr>
              <th scope="col">Record</th>
              {columns.map(([key, label]) => (
                <th key={key} scope="col" className="num">
                  {label}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, all ? undefined : FIRST).map((item, index) => {
              const { title, detail } = describe(state, item);
              const change = effects && effect(state, item);
              return (
                <tr role="row" key={`${item.provenance.row_hash}-${index}`}>
                  <th role="rowheader" scope="row">
                    {title}
                    {detail && <small>{detail}</small>}
                    {change && <small>{change.text}</small>}
                    {mixed && (
                      <small>{day(item.provenance.effective_at)}</small>
                    )}
                  </th>
                  {columns.map(([key, label]) => (
                    <td
                      key={key}
                      role="cell"
                      data-label={label}
                      className="num"
                    >
                      {cell(item, key)}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {!all && rows.length > FIRST && (
        <button
          type="button"
          className="text-button"
          onClick={() => setAll(true)}
        >
          Show all {rows.length} records
        </button>
      )}
    </div>
  );
}
