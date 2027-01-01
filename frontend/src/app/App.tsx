import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useState,
} from "react";
import { MessageCircle, X } from "lucide-react";
import { Assistant } from "../assistant/Assistant";
import { describe } from "../assistant/context";
import { Session } from "../assistant/session";
import { CardToolsProvider, type CardTools } from "../assistant/tools";
import { load } from "../shared/api";
import type { PageContext, Plan, State } from "../shared/types";
import { Explore } from "../explore/Explore";
import { Overview } from "../overview/Overview";
import { Mark } from "./Mark";
import { Rail, TabBar } from "./Nav";
import { PageGuard } from "./PageGuard";
import { ROUTES } from "./routes";
import { useStore } from "./store";
import { sheetQuery, workspace } from "./workspace";
import "../ui/tokens.css";
import "../ui/base.css";
import "../ui/controls.css";
import "./shell.css";
import "../assistant/assistant.css";
import "../ui/pages.css";

// The pages people open less often load when they are first visited.
const Setup = lazy(() => import("../setup/Setup"));
const GoalDialog = lazy(() => import("../goal/GoalDialog"));
const Studio = lazy(() =>
  import("../studio/Studio").then((m) => ({ default: m.Studio })),
);
const Journal = lazy(() => import("../journal/Journal"));
const Practice = lazy(() => import("../practice/Practice"));
const Sources = lazy(() => import("../sources/Sources"));
const Settings = lazy(() => import("../settings/Settings"));

function Waiting() {
  return (
    <div className="stack" role="status">
      <span className="sr-only">Loading…</span>
      <span className="skeleton" style={{ height: 120 }} />
      <span className="skeleton" style={{ height: 220 }} />
    </div>
  );
}

function useNarrow() {
  const [narrow, setNarrow] = useState(() => matchMedia(sheetQuery).matches);
  useEffect(() => {
    const query = matchMedia(sheetQuery);
    const change = () => setNarrow(query.matches);
    query.addEventListener("change", change);
    return () => query.removeEventListener("change", change);
  }, []);
  return narrow;
}

function Desk({
  state,
  refresh,
  reload,
}: {
  state: State;
  refresh: () => Promise<void>;
  /** The same, for a page that needs the new state to decide what to do next. */
  reload: () => Promise<State>;
}) {
  const { route, page, assistant, resume } = useStore(workspace);
  const [session] = useState(() => new Session(state, workspace, refresh));
  const { turns } = useStore(session);
  const [revision, setRevision] = useState<Plan | null>(null);
  const narrow = useNarrow();
  const [seen] = useState(() => new Set<string>());
  const firstView = useMemo(() => {
    const first = !seen.has(page);
    seen.add(page);
    return first;
  }, [page, seen]);
  const full = route === "ai";
  const open = full || assistant;

  useEffect(() => session.setBook(state), [session, state]);
  useEffect(() => {
    const stops = [workspace.listen(), session.listen()];
    return () => {
      for (const stop of stops) stop();
      session.dispose();
    };
  }, [session]);
  useEffect(() => {
    document.title = `${ROUTES[route].title} · Kosh`;
  }, [route]);
  useLayoutEffect(() => {
    const measure = () => {
      const page = document.getElementById("main-content");
      if (page)
        document.documentElement.style.setProperty(
          "--scrollbar",
          `${page.offsetWidth - page.clientWidth}px`,
        );
    };
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, []);
  useEffect(() => {
    const shortcut = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== "k" || !(event.ctrlKey || event.metaKey))
        return;
      event.preventDefault();
      const input = document.getElementById("question");
      if (!input?.getClientRects().length) workspace.ask();
      else if (document.activeElement === input) workspace.close();
      else input.focus();
    };
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, []);

  const tools = useMemo<CardTools>(
    () => ({
      state,
      ask: (question) => {
        workspace.ask();
        void session.send(question);
      },
      show: (element) => workspace.show(element),
      explore: (inputs) => {
        workspace.preview(inputs);
        workspace.go("scenario");
      },
      inspect: (id) => {
        workspace.set({ instrument: id });
        workspace.show("overview.allocation", id);
      },
      openTest: (result) => {
        workspace.set({ result, testing: false });
        workspace.go("lab");
      },
      revise: (change) => {
        const plan = { ...state.plan, ...change };
        // The server writes money with two decimals. Whole rupees read better in a form.
        const tidy = (value: string) => value.replace(/\.00$/, "");
        setRevision({
          ...plan,
          target: tidy(plan.target),
          monthly: tidy(plan.monthly),
        });
      },
    }),
    [session, state],
  );
  /** A page hands over what is selected, with an optional question about it. */
  const handOver = useCallback(
    (context: PageContext, question?: string) => {
      const known = Object.keys(context).length > 0;
      workspace.ask(
        known ? { label: describe(context, state), context } : null,
      );
      if (question) void session.send(question);
    },
    [session, state],
  );
  const last = turns.at(-1);

  return (
    <CardToolsProvider value={tools}>
      <div
        className="app"
        data-assistant={open ? (full ? "full" : "dock") : "closed"}
      >
        <a
          className="skip"
          href="#main-content"
          onClick={(event) => {
            event.preventDefault();
            document
              .querySelector<HTMLElement>(
                full ? "#assistant textarea" : "#main-content",
              )
              ?.focus();
          }}
        >
          Skip to content
        </a>
        <Rail sample={state.sample} />
        <div className="canvas" hidden={full} inert={narrow && open}>
          <header className="topbar">
            <h1>{ROUTES[page].title}</h1>
            <span className="tag book-tag">
              {state.sample ? "Sample book" : "Your book"}
            </span>
            <button
              id="ask-kosh"
              type="button"
              className="ask-kosh"
              aria-expanded={open}
              aria-controls="assistant"
              onClick={() => (assistant ? workspace.close() : workspace.ask())}
            >
              <MessageCircle size={17} aria-hidden="true" />
              Ask Kosh
              <kbd aria-hidden="true">Ctrl K</kbd>
            </button>
          </header>
          <main
            id="main-content"
            tabIndex={-1}
            data-route={page}
            data-first-view={firstView}
            key={page}
          >
            <div className="page">
              <PageGuard>
                <Suspense fallback={<Waiting />}>
                  {page === "overview" && (
                    <Overview
                      state={state}
                      onAsk={handOver}
                      onRevise={() => setRevision(state.plan)}
                    />
                  )}
                  {page === "scenario" && (
                    <Explore
                      state={state}
                      refresh={refresh}
                      onAsk={handOver}
                      onRevise={setRevision}
                    />
                  )}
                  {page === "lab" && (
                    <Studio state={state} refresh={refresh} onAsk={handOver} />
                  )}
                  {page === "paper" && (
                    <Practice state={state} onAsk={handOver} />
                  )}
                  {page === "journal" && (
                    <Journal
                      state={state}
                      reload={reload}
                      onOpenTest={(run) => tools.openTest({ run })}
                    />
                  )}
                  {page === "sources" && (
                    <Sources state={state} refresh={refresh} onAsk={handOver} />
                  )}
                  {page === "profile" && (
                    <Settings state={state} session={session} reload={reload} />
                  )}
                </Suspense>
              </PageGuard>
            </div>
          </main>
        </div>
        <Assistant session={session} open={open} full={full} />
        {resume && last && (
          <div className="resume">
            <p>{last.blocks[0]?.text}</p>
            <button
              type="button"
              className="secondary"
              onClick={() => workspace.ask()}
            >
              Back to chat
            </button>
            <button
              type="button"
              className="icon-button"
              aria-label="Stay on this page"
              onClick={() => workspace.set({ resume: false })}
            >
              <X size={17} aria-hidden="true" />
            </button>
          </div>
        )}
        <TabBar />
        <p className="sr-only" role="status">
          {ROUTES[route].title}
        </p>
      </div>
      {revision && (
        <Suspense>
          <GoalDialog
            state={state}
            initial={revision}
            refresh={refresh}
            onClose={() => setRevision(null)}
            onSaved={() => {
              setRevision(null);
              workspace.preview(null);
            }}
          />
        </Suspense>
      )}
    </CardToolsProvider>
  );
}

export default function App() {
  const [state, setState] = useState<State | null>(null);
  const [error, setError] = useState("");
  const reload = useCallback(async () => {
    const next = await load();
    setState(next);
    setError("");
    return next;
  }, []);
  const refresh = useCallback(async () => void (await reload()), [reload]);
  const open = useCallback(() => {
    setError("");
    refresh().catch((cause: Error) => setError(cause.message));
  }, [refresh]);
  useEffect(open, [open]);

  if (!state)
    return (
      <main className="boot">
        <Mark size={40} />
        <h1>Kosh</h1>
        {error ? (
          <div className="notice error" role="alert">
            <p>{error}</p>
            <button type="button" className="secondary" onClick={open}>
              Try again
            </button>
          </div>
        ) : (
          <p role="status">Opening your book…</p>
        )}
      </main>
    );
  if (!state.setup.complete)
    return (
      <Suspense
        fallback={
          <main className="boot">
            <Mark size={40} />
          </main>
        }
      >
        <Setup state={state} refresh={reload} />
      </Suspense>
    );
  return (
    <Desk
      key={state.setup.book_id}
      state={state}
      refresh={refresh}
      reload={reload}
    />
  );
}
