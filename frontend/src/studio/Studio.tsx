import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import { request } from "../shared/api";
import type { State } from "../shared/types";
import type { Ask } from "../overview/Overview";
import { day, time } from "../ui/format";
import { PriceImport } from "./PriceImport";
import { OneDay, Result } from "./Result";
import {
  draftOf,
  ruleList,
  type Prices,
  type ReadyRules,
  type RuleVersion,
} from "./runs";
import { onScreen } from "./screen";
import { Steps } from "../ui/Steps";
import { Setup, Tested } from "./Setup";
import { remember, useRecord } from "./useRecord";
import "./studio.css";

type Catalog = { ready: ReadyRules; versions: RuleVersion[]; prices: Prices[] };

/**
 * Replays a rule on past prices beside simply holding. The test being set up and the result on
 * screen both live in the workspace, so the assistant and the other pages see the same ones.
 */
export function Studio({
  state,
  refresh,
  onAsk,
}: {
  state: State;
  refresh: () => Promise<void>;
  onAsk: Ask;
}) {
  const { result, test, testing, wanted } = useStore(workspace);
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [error, setError] = useState("");
  const [finished, setFinished] = useState("");
  const heading = useRef<HTMLHeadingElement>(null);
  const importing = useRef<HTMLDetailsElement>(null);
  const shown = onScreen(state, result);
  const { record, error: unread, retry } = useRecord(shown?.run);

  const read = useCallback(async () => {
    const [ready, versions, datasets] = await Promise.all([
      request<ReadyRules>("/strategies"),
      request<RuleVersion[]>("/strategies/versions"),
      request<{ sample: Prices; imported: Prices[] }>("/datasets"),
    ]);
    setCatalog({
      ready,
      versions,
      prices: [
        ...(state.sample ? [{ ...datasets.sample, id: "sample" }] : []),
        ...datasets.imported,
      ],
    });
    setError("");
  }, [state.sample]);
  const load = useCallback(() => {
    read().catch((cause: Error) => setError(cause.message));
  }, [read]);
  useEffect(load, [load]);

  const rules = useMemo(
    () => (catalog ? ruleList(catalog.ready, catalog.versions) : []),
    [catalog],
  );
  const held = useMemo(
    () => state.portfolio.holdings.map((item) => item.instrument),
    [state.portfolio.holdings],
  );
  // The person or the assistant asked for a changed test. It starts from the one on screen, so
  // it waits for that test's settings.
  useEffect(() => {
    const starting = !testing && !!shown;
    if (!wanted || !catalog || (starting && !record)) return;
    const base =
      starting && record ? draftOf(record, rules, catalog.prices, held) : test;
    workspace.set({
      test: { ...base, ...wanted },
      testing: true,
      wanted: null,
    });
  }, [wanted, catalog, testing, shown, record, rules, held, test]);
  // Move to the new result once it is drawn, because on a small screen it sits above the form.
  useEffect(() => {
    if (finished && shown?.run === finished) heading.current?.focus();
  }, [finished, shown?.run]);

  if (error && !catalog)
    return (
      <div className="notice error" role="alert">
        <p>{error}</p>
        <button type="button" className="text-button" onClick={load}>
          Try again
        </button>
      </div>
    );
  if (!catalog)
    return (
      <div className="stack" role="status">
        <span className="sr-only">Loading rules and prices…</span>
        <span className="skeleton" style={{ height: 320 }} />
      </div>
    );
  const earlier = state.runs.filter((run) => run.report);
  const setup = (
    <Setup
      state={state}
      rules={rules}
      prices={catalog.prices}
      onCancel={shown ? () => workspace.set({ testing: false }) : undefined}
      onRule={(version) =>
        setCatalog({ ...catalog, versions: [version, ...catalog.versions] })
      }
      onRun={async (run) => {
        if (run.result) remember(run);
        await refresh();
        if (!run.result) return;
        workspace.set({ result: { run: run.id }, testing: false });
        setFinished(run.id);
        await read();
      }}
    />
  );
  return (
    <div className="studio" data-result={!!shown}>
      {shown ? (
        <>
          <Result
            shown={shown}
            record={record}
            problem={unread ? { text: unread, retry } : undefined}
            heading={heading}
            onAsk={onAsk}
          />
          <div className="stack aside">
            {testing ? (
              setup
            ) : (
              <Tested
                report={shown.report}
                onChange={() => workspace.set({ wanted: {} })}
              />
            )}
            {record && <OneDay state={state} shown={shown} record={record} />}
            {earlier.length > 1 && (
              <label className="panel earlier">
                <span className="label">Earlier tests</span>
                <select
                  value={shown.run}
                  onChange={(event) =>
                    workspace.set({ result: { run: event.target.value } })
                  }
                >
                  {earlier.map((run) => (
                    <option key={run.id} value={run.id}>
                      {run.report!.rule}, {day(run.created_at)} at{" "}
                      {time(run.created_at)}
                    </option>
                  ))}
                </select>
              </label>
            )}
          </div>
        </>
      ) : (
        <>
          <header className="intro">
            <h2>Does a trading rule beat simply holding?</h2>
            <p className="muted">
              Kosh replays a rule on past prices, one day at a time, and draws
              it beside buying once and holding. Trading costs come off both.
              Nothing here places an order.
            </p>
            {!catalog.prices.length && (
              <div className="notice">
                <p>
                  First it needs daily prices for something you hold. Kosh
                  doesn’t download them, so you add your own file.
                </p>
                <button
                  type="button"
                  className="primary"
                  onClick={() => workspace.show("lab.prices")}
                >
                  Add price history
                </button>
              </div>
            )}
          </header>
          {setup}
          <Steps
            title="What you’ll see"
            steps={[
              [
                "Where each one ends",
                "The rule and buying once and holding, with the same money and dates.",
              ],
              [
                "The way there",
                "A chart of every day, with each simulated trade marked and the largest fall.",
              ],
              [
                "The final check",
                "The last stretch of days on its own. A rule that only did well earlier shows up here.",
              ],
            ]}
          />
        </>
      )}
      <details className="panel" data-focus="lab.prices" ref={importing}>
        <summary>Bring your own prices</summary>
        <PriceImport
          state={state}
          onSaved={async (id) => {
            await read();
            workspace.set({ wanted: { prices: id, dates: null, split: null } });
            if (importing.current) importing.current.open = false;
          }}
        />
      </details>
    </div>
  );
}
