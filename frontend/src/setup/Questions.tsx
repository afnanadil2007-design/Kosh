import {
  CASH_USES,
  CONTRIBUTIONS,
  DEPTHS,
  PURPOSES,
  READINGS,
} from "./answers";
import type { Plan, Profile } from "../shared/types";
import { Choices, Field, MoneyInput } from "../shared/controls";
import { GOAL_NAMES, UNNAMED } from "../goal/names";
import { Pills } from "../ui/Pills";

type Answer = {
  profile: Profile;
  plan: Plan;
  onEdit: (profile: Partial<Profile>, plan?: Partial<Plan>) => void;
};

export function You({ profile, onEdit }: Answer) {
  return (
    <>
      <header>
        <h1 tabIndex={-1}>How much should Kosh explain?</h1>
        <p className="muted">
          You can change this later, or ask for a simpler answer at any time.
        </p>
      </header>
      <Choices
        legend="Pick what fits you"
        value={profile.depth}
        onChange={(depth) => onEdit({ depth })}
        options={DEPTHS}
      />
    </>
  );
}

export function Purpose({ profile, plan, onEdit }: Answer) {
  const named = [UNNAMED, ...Object.values(GOAL_NAMES)].includes(plan.title);
  return (
    <>
      <header>
        <h1 tabIndex={-1}>What brings you here?</h1>
        <p className="muted">
          It decides what Kosh suggests first, and names your goal if you set
          one.
        </p>
      </header>
      <Choices
        tiles
        legend="Pick the closest"
        value={profile.purpose}
        onChange={(purpose) =>
          onEdit(
            { purpose, ...(purpose !== "other" && { custom_purpose: "" }) },
            named ? { title: GOAL_NAMES[purpose] ?? UNNAMED } : undefined,
          )
        }
        options={PURPOSES}
      />
      {profile.purpose === "other" && (
        <Field label="What is it? (optional)">
          {(props) => (
            <input
              {...props}
              maxLength={80}
              value={profile.custom_purpose ?? ""}
              onChange={(event) =>
                onEdit({ custom_purpose: event.target.value })
              }
            />
          )}
        </Field>
      )}
    </>
  );
}

export function Preferences({ profile, plan, onEdit }: Answer) {
  return (
    <>
      <header>
        <h1 tabIndex={-1}>A few preferences</h1>
        <p className="muted">
          All optional. A goal starts from the first two, and you can still
          change them there.
        </p>
      </header>
      <div className="panel rows preferences">
        <Pills
          legend="Do you add money?"
          hint="Only a steady monthly amount can go into a goal’s path."
          value={profile.contribution}
          onChange={(contribution) =>
            onEdit(
              { contribution },
              contribution === "regular" ? undefined : { monthly: "0" },
            )
          }
          options={CONTRIBUTIONS}
        >
          {profile.contribution === "regular" && (
            <MoneyInput
              scale="contribution"
              label="How much a month?"
              hint="An estimate is fine."
              value={plan.monthly === "0" ? "" : plan.monthly}
              onChange={(monthly) => onEdit({}, { monthly: monthly || "0" })}
            />
          )}
        </Pills>
        <Pills
          legend="Could some of your cash go towards a goal?"
          hint="If not, Kosh leaves all of it out."
          value={profile.liquidity}
          onChange={(liquidity) =>
            onEdit(
              { liquidity },
              liquidity === "available" ? undefined : { cash: "0" },
            )
          }
          options={CASH_USES}
        />
        <Pills
          legend="What would you like to read about first?"
          hint="Sources lists these guides and news first."
          value={profile.interests}
          onChange={(interests) => onEdit({ interests })}
          options={READINGS}
        />
      </div>
      <details className="more" open={!!profile.note}>
        <summary>Add a note for yourself</summary>
        <Field
          label="Note"
          hint="It stays on this computer, and you can delete it in Settings."
        >
          {(props) => (
            <textarea
              {...props}
              maxLength={500}
              value={profile.note}
              onChange={(event) => onEdit({ note: event.target.value })}
            />
          )}
        </Field>
      </details>
    </>
  );
}
