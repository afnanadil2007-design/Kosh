import { useEffect, useRef, useState, type ReactNode } from "react";
import { Mark } from "../app/Mark";
import { useStore } from "../app/store";
import { workspace } from "../app/workspace";
import { request } from "../shared/api";
import type { Plan, Profile, State } from "../shared/types";
import { Notice } from "../shared/controls";
import { GoalForm } from "../goal/GoalForm";
import { Check } from "./Check";
import { SetupDraft } from "./draft";
import { Preferences, Purpose, You } from "./Questions";
import { Records } from "./Records";
import { Seen } from "./Seen";
import { leave, STAGES, stepOf, viewAt, visit, type View } from "./views";
import { Welcome } from "./Welcome";
import "./setup.css";

function Steps({
  view,
  reached,
  onOpen,
}: {
  view: View;
  reached: number;
  onOpen: (view: View) => void;
}) {
  const at = STAGES.findIndex(([, views]) => views.includes(view));
  return (
    <nav aria-label="Setup steps">
      <ol className="setup-steps">
        {STAGES.map(([name, [first]], index) => (
          <li key={name} data-done={index < at}>
            <button
              type="button"
              aria-current={index === at ? "step" : undefined}
              disabled={index !== at && stepOf(first!) > reached}
              onClick={() => index !== at && onOpen(first!)}
            >
              {name}
            </button>
          </li>
        ))}
      </ol>
      <p className="setup-now">
        <strong>{STAGES[at]?.[0]}</strong> {at + 1} of {STAGES.length}
      </p>
    </nav>
  );
}

/**
 * One question at a time, with the way on and the way back always in the same place. The server
 * remembers the furthest step reached, so looking back at an answer changes nothing by itself.
 */
export default function Setup({
  state,
  refresh,
}: {
  state: State;
  refresh: () => Promise<State>;
}) {
  const [draft] = useState(() => new SetupDraft(state.setup));
  const { profile, plan, saving, saved, error } = useStore(draft);
  const [view, setView] = useState<View>(() => viewAt(state.setup.step));
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState("");
  const page = useRef<HTMLDivElement>(null);
  const finished = useRef(false);

  useEffect(() => draft.adopt(state.setup), [draft, state.setup]);
  useEffect(() => draft.listen(), [draft]);
  useEffect(() => {
    const moved = () => {
      if (!finished.current) setView(viewAt(draft.step));
    };
    window.addEventListener("popstate", moved);
    return () => window.removeEventListener("popstate", moved);
  }, [draft]);
  useEffect(() => {
    if (view === "welcome") return;
    page.current?.scrollTo(0, 0);
    page.current?.querySelector<HTMLElement>("h1")?.focus();
  }, [view]);

  const show = (next: View) => {
    setProblem("");
    visit(next);
    setView(next);
  };
  const run = (action: () => Promise<void>) => {
    setBusy(true);
    setProblem("");
    action()
      .catch((cause: Error) => setProblem(cause.message))
      .finally(() => setBusy(false));
  };
  const go = (next: View) =>
    run(async () => {
      await draft.save(stepOf(next));
      show(next);
    });
  const update = async () => {
    const next = await refresh();
    draft.adopt(next.setup);
    return next;
  };
  const close = async () => {
    finished.current = true;
    await leave();
    workspace.set({ route: "overview", page: "overview", previous: null });
    await refresh();
  };
  const edit = (change: Partial<Profile>, goal?: Partial<Plan>) =>
    draft.edit({
      profile: { ...draft.get().profile, ...change },
      ...(goal && { plan: { ...draft.get().plan, ...goal } }),
    });

  if (view === "welcome")
    return (
      <Welcome
        state={state}
        onStart={async () => {
          await draft.save(1);
          show("you");
        }}
        onOpened={close}
      />
    );

  const recorded = state.portfolio.approved_entries > 0;
  // Once every question has been seen, changing one leads straight back to the check.
  const answered = draft.step === stepOf("check");
  const on = (next: View): ReactNode => (
    <button
      type="button"
      className="primary"
      disabled={busy}
      onClick={() => go(answered ? "check" : next)}
    >
      {answered ? "Back to your answers" : "Continue"}
    </button>
  );
  const answers = { profile, plan, onEdit: edit };
  const screens: Record<
    Exclude<View, "welcome">,
    { back: View; body: ReactNode; next: ReactNode }
  > = {
    you: { back: "welcome", body: <You {...answers} />, next: on("records") },
    records: {
      back: "you",
      body: (
        <Records
          state={state}
          refresh={update}
          onRecorded={() => show("seen")}
          onSample={async (persona) => {
            const { revision } = await draft.save();
            await request("/sample", {
              persona,
              expected_revision: revision,
              example_plan: true,
            });
            await update();
            show("seen");
          }}
        />
      ),
      next: recorded ? (
        on("seen")
      ) : (
        <button
          type="button"
          className="secondary"
          disabled={busy}
          onClick={() =>
            run(async () => {
              const { revision, step } = await draft.save();
              if (step < 2) {
                await request("/setup/skip-source", {
                  expected_revision: revision,
                });
                await update();
              }
              await draft.save(stepOf("purpose"));
              show(answered ? "check" : "purpose");
            })
          }
        >
          Skip for now
        </button>
      ),
    },
    seen: {
      back: "records",
      body: <Seen state={state} profile={profile} onEdit={edit} />,
      next: on("purpose"),
    },
    purpose: {
      back: recorded ? "seen" : "records",
      body: <Purpose {...answers} />,
      next: on("preferences"),
    },
    preferences: {
      back: "purpose",
      body: <Preferences {...answers} />,
      next: on("check"),
    },
    check: {
      back: "preferences",
      body: <Check state={state} {...answers} onOpen={show} />,
      next: (
        <button
          type="button"
          className="primary"
          disabled={busy}
          onClick={() =>
            run(async () => {
              const { revision, profile: approved } = await draft.save();
              await request("/finish", {
                expected_revision: revision,
                profile: approved,
              });
              await close();
            })
          }
        >
          {state.sample ? "Open the sample" : "Open my book"}
        </button>
      ),
    },
    goal: {
      back: "check",
      body: (
        <>
          <header>
            <h1 tabIndex={-1}>Set a goal</h1>
            <p className="muted">
              Kosh works out where a steady plan would get you. Setting it also
              finishes setup.
            </p>
          </header>
          <div className="panel">
            <GoalForm
              state={state}
              profile={profile}
              plan={plan}
              onChange={(next) => draft.edit({ plan: next })}
              beforeSaving={() => draft.save()}
              onSaved={close}
            />
          </div>
        </>
      ),
      next: null,
    },
  };
  const { back, body, next } = screens[view];
  return (
    <div className="setup">
      <header className="setup-head">
        <p className="wordmark">
          <Mark size={24} /> <span>Kosh</span>
        </p>
        <Steps view={view} reached={draft.step} onOpen={show} />
        {state.sample && <span className="tag">Sample book</span>}
      </header>
      <div className="setup-page" data-view={view} ref={page}>
        <main id="main-content" tabIndex={-1}>
          <div className="setup-view" key={view}>
            {body}
          </div>
        </main>
        <footer className="setup-foot">
          {(problem || error) && (
            <Notice error>
              <p>{problem || error}</p>
              {error && (
                <p>
                  What you entered is still on screen. If you changed this book
                  in another window, you can{" "}
                  <button
                    type="button"
                    className="text-button"
                    onClick={() =>
                      run(async () => {
                        await draft.reload();
                        await refresh();
                      })
                    }
                  >
                    load the answers saved there
                  </button>{" "}
                  instead.
                </p>
              )}
            </Notice>
          )}
          <div className="setup-actions">
            <button
              type="button"
              className="secondary"
              disabled={busy}
              onClick={() => show(back)}
            >
              Back
            </button>
            <small>
              {saving ? (
                "Saving…"
              ) : saved ? (
                <>
                  Saved<span> on this computer</span>
                </>
              ) : (
                "Not saved yet"
              )}
            </small>
            {next}
          </div>
        </footer>
      </div>
    </div>
  );
}
