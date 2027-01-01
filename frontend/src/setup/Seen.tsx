import type { Plan, Profile, State } from "../shared/types";
import { gaps } from "../sources/observations";
import { HoldingName } from "../ui/Holding";
import { Pills } from "../ui/Pills";
import { Strip } from "../ui/Strip";
import { day, inr, naming } from "../ui/format";
import { balances, colours } from "../ui/holdings";

type Pattern = NonNullable<State["pattern"]>;

/** Deposits in the records suggest how someone invests. Only they can say whether that is right. */
function Habit({
  state,
  pattern,
  profile,
  onEdit,
}: {
  state: State;
  pattern: Pattern;
  profile: Profile;
  onEdit: (profile: Partial<Profile>, plan?: Partial<Plan>) => void;
}) {
  const deposits = state.sources
    .filter((source) => source.status === "approved")
    .flatMap((source) => source.observations)
    .filter((item) => item.kind === "deposit" && item.amount)
    .sort((a, b) =>
      a.provenance.effective_at.localeCompare(b.provenance.effective_at),
    );
  const first = deposits[0];
  const last = deposits.at(-1);
  if (!first?.amount || !last) return null;
  const regular = pattern.value === "regular";
  const when = `from ${day(first.provenance.effective_at)} to ${day(last.provenance.effective_at)}`;
  return (
    <section className="panel">
      <Pills
        legend="Is this how you usually invest?"
        hint={
          regular
            ? `Your records show ${inr(first.amount)} added ${deposits.length} times, ${when}.`
            : `Your records show ${deposits.length} deposits of different sizes, ${when}.`
        }
        value={profile.pattern === "confirmed" ? "yes" : profile.pattern}
        onChange={(answer) =>
          answer === "yes"
            ? onEdit(
                { pattern: "confirmed", contribution: pattern.value },
                { monthly: regular ? first.amount! : "0" },
              )
            : onEdit(
                { pattern: answer, contribution: "unsure" },
                { monthly: "0" },
              )
        }
        options={[
          ["yes", "Yes"],
          ["edited", "No"],
          ["unsure", "Not sure"],
        ]}
      />
    </section>
  );
}

export function Seen({
  state,
  profile,
  onEdit,
}: {
  state: State;
  profile: Profile;
  onEdit: (profile: Partial<Profile>, plan?: Partial<Plan>) => void;
}) {
  const { equity, known_subtotal } = state.portfolio;
  const whole = equity.value !== null;
  const total = equity.value ?? known_subtotal.value;
  const rows = balances(state).sort(
    (a, b) => Number(b.value ?? -1) - Number(a.value ?? -1),
  );
  const paint = colours(state);
  const missing = gaps(state);
  return (
    <>
      <header>
        <h1 tabIndex={-1}>Here’s what Kosh can see</h1>
        <p className="muted">
          All of it comes from the records you saved. Nothing is estimated.
        </p>
      </header>
      <div className={missing.length ? "seen" : undefined}>
        <section className="panel stack" aria-labelledby="seen-total">
          <div>
            <h2 id="seen-total" className="muted">
              {whole ? "Everything you’ve recorded" : "What Kosh can price"}
            </h2>
            <strong className="hero">
              {total === null ? "Not known yet" : inr(total)}
            </strong>
          </div>
          {whole && (
            <Strip
              scale={Number(total)}
              parts={rows.map((row) => ({
                id: row.instrument,
                label: naming(row.instrument, row.name).name,
                size: Number(row.value ?? 0),
                colour: paint(row.instrument),
              }))}
            />
          )}
          <ul className="rows balances">
            {rows.map((row) => (
              <li key={row.instrument}>
                <span
                  className="key"
                  style={{ background: paint(row.instrument) }}
                />
                <HoldingName id={row.instrument} name={row.name} />
                <span className="num">
                  <strong>
                    {row.value === null ? "Not known" : inr(row.value)}
                  </strong>
                  {row.value !== null && <small>{day(row.as_of)}</small>}
                </span>
              </li>
            ))}
          </ul>
        </section>
        {missing.length > 0 && (
          <section className="panel stack" aria-labelledby="seen-missing">
            <h2 id="seen-missing">Not recorded</h2>
            <ul className="rows gaps">
              {missing.map((gap) => (
                <li key={gap.title}>
                  <strong>{gap.title}</strong>
                  <p className="muted small">{gap.detail}</p>
                </li>
              ))}
            </ul>
          </section>
        )}
      </div>
      {state.pattern && (
        <Habit
          state={state}
          pattern={state.pattern}
          profile={profile}
          onEdit={onEdit}
        />
      )}
      {state.schedules.length > 0 && (
        <p className="muted small">
          Your records also mention a planned SIP. That shows a plan, not that
          the money went in, so Kosh doesn’t count it.
        </p>
      )}
    </>
  );
}
