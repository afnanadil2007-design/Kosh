import type { ExploreContext, PageContext } from "../shared/types";
import type { Outcome } from "../practice/order";
import type { LineId } from "../studio/screen";
import {
  currentRoute,
  ELEMENTS,
  type ElementId,
  type Intent,
  type Pointing,
  type Preview,
  type RouteId,
  type ViewId,
} from "./routes";
import { saved, Store } from "./store";

/** Something a page handed to the assistant, such as one strategy result. */
export type Attachment = {
  label: string;
  context: PageContext;
  draft?: ExploreContext;
};

/** A strategy test on screen, with the line and day picked in it. */
export type WorkspaceResult = {
  run: string;
  line?: LineId;
  date?: string;
  /** Shows how far it was below its highest point instead of its value. */
  falls?: boolean;
};

/** A strategy test being set up. Anything left null follows the chosen rule and prices. */
export type TestDraft = {
  rule: string | null;
  prices: string | null;
  dates: { start: string; end: string; check: string } | null;
  money: string;
  split: Record<string, string> | null;
  fee: string;
  gap: string;
  cadence: "monthly" | "quarterly";
};

/** A practice order being filled in. Without a choice, it is for the first investment listed. */
export type OrderDraft = {
  side: "buy" | "sell";
  instrument: string | null;
  units: string;
  outcome: Outcome;
};

export type ExploreMode = "price" | "mix" | "goal";
const boardOf: Record<ExploreMode, ElementId> = {
  price: "explore.prices",
  mix: "explore.mix",
  goal: "explore.goal",
};
const modeOf: Partial<Record<ElementId, ExploreMode>> = {
  "explore.prices": "price",
  "explore.mix": "mix",
  "explore.goal": "goal",
};

export type SourcesPart = "records" | "documents" | "research";
const partOf: Partial<Record<ElementId, SourcesPart>> = {
  "sources.add": "records",
  "sources.records": "records",
  "sources.documents": "documents",
  "sources.research": "research",
};

type State = {
  route: RouteId;
  previous: RouteId | null;
  /** The page behind the full assistant view, so returning restores it. */
  page: Exclude<RouteId, "ai">;
  /** A what-if on screen. It is never saved, and both Explore and the assistant use it. */
  preview: Preview | null;
  /** The kind of what-if Explore shows. */
  explore: ExploreMode;
  /** The part of Sources that is open. */
  sources: SourcesPart;
  view: ViewId;
  instrument: string | null;
  result: WorkspaceResult | null;
  /** A test the person chose to write about in the Journal or practise with. */
  handoff: { run: string; line?: LineId } | null;
  test: TestDraft;
  /** Whether the form for a new test is open beside a finished one. */
  testing: boolean;
  /** Changes to put in that form as soon as Strategy Studio has what it needs to open it. */
  wanted: Partial<TestDraft> | null;
  /** Goes up when the list of conversations is pointed at, since it may be folded away. */
  listed: number;
  /** The practice account on screen, and the order someone last placed or looked into. */
  practice: { account: string; order?: string } | null;
  order: OrderDraft;
  /** Balances to put in the records form as soon as it is on screen. */
  typed: { isin: string; units: string; cash: string } | null;
  attachment: Attachment | null;
  assistant: boolean;
  /** On a small screen the assistant steps aside after opening a page, and offers a way back. */
  resume: boolean;
};

type IntentOf<K extends Intent["kind"]> = Extract<Intent, { kind: K }>;

export const DOCK = { min: 360, max: 520, initial: 400 };

async function appears(find: () => HTMLElement | undefined) {
  const deadline = performance.now() + 3000;
  for (;;) {
    const element = find();
    if (element?.getClientRects().length) return element;
    if (performance.now() > deadline) return null;
    await new Promise((resolve) => setTimeout(resolve, 30));
  }
}

const routeElement = (route: RouteId) => () =>
  Array.from(document.querySelectorAll<HTMLElement>("[data-route]")).find(
    (element) => element.dataset.route === route,
  );

const control = (id: ElementId, entity?: string | null) => () => {
  const named = Array.from(
    document.querySelectorAll<HTMLElement>("[data-focus]"),
  ).find(
    (element) =>
      element.dataset.focus === id && element.getClientRects().length,
  );
  if (!named || !entity) return named;
  return (
    Array.from(named.querySelectorAll<HTMLElement>("[data-entity]")).find(
      (element) => element.dataset.entity === entity,
    ) ?? named
  );
};

/**
 * Centres a control in its own column, unless all of it can already be seen there.
 * scrollIntoView would also shift the whole window.
 */
export function centre(element: HTMLElement) {
  let box = element.parentElement;
  while (box && !/auto|scroll/.test(getComputedStyle(box).overflowY))
    box = box.parentElement;
  if (!box) return;
  const inner = element.getBoundingClientRect();
  const around = box.getBoundingClientRect();
  // The glass bar lies over the top of the column.
  const bar = parseFloat(getComputedStyle(box).scrollPaddingTop) || 0;
  const outer = {
    top: around.top + bar,
    bottom: around.bottom,
    height: around.height - bar,
  };
  if (inner.top >= outer.top && inner.bottom <= outer.bottom) return;
  // Something taller than the column starts at its top, so its heading is what you see first.
  const spare = Math.max(16, (outer.height - inner.height) / 2);
  box.scrollTop += inner.top - outer.top - spare;
}

export function spotlight(element: HTMLElement) {
  for (let box: HTMLElement | null = element; box; box = box.parentElement)
    if (box instanceof HTMLDetailsElement) box.open = true;
  centre(element);
  element.removeAttribute("data-spotlight");
  void element.offsetWidth; // Restarts the highlight when the same control is shown twice.
  element.setAttribute("data-spotlight", "");
  setTimeout(() => element.removeAttribute("data-spotlight"), 2400);
}

export class Workspace extends Store<State> {
  /** Counts the person's own navigation. The assistant yields if it changed mid-question. */
  moves = 0;
  private expected: RouteId | null = null;
  /** The full address behind the assistant's own page, such as one Journal entry. */
  private spot = "overview";
  private byAssistant = false;
  private scrolls = new Map<RouteId, number>();
  private kept: Partial<Record<ExploreMode, Preview>> = {};

  constructor() {
    const route = currentRoute();
    super({
      route,
      previous: null,
      page: route === "ai" ? "overview" : route,
      preview: null,
      explore: "price",
      sources: "records",
      view: "mix",
      instrument: null,
      result: null,
      handoff: null,
      test: {
        rule: null,
        prices: null,
        dates: null,
        money: "100000",
        split: null,
        fee: "0.1",
        gap: "0.05",
        cadence: "monthly",
      },
      testing: false,
      wanted: null,
      listed: 0,
      practice: null,
      order: { side: "buy", instrument: null, units: "", outcome: "fill" },
      typed: null,
      attachment: null,
      assistant: false,
      resume: false,
    });
  }

  listen() {
    const change = () => {
      const route = currentRoute();
      if (route !== "ai") this.spot = location.hash.slice(1) || route;
      this.arrived(route);
    };
    change();
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }

  private arrived(route: RouteId) {
    const { route: previous, page, attachment } = this.get();
    if (route === previous) return;
    const main = document.getElementById("main-content");
    if (main && previous !== "ai") this.scrolls.set(previous, main.scrollTop);
    // Anything not started by go() is the browser's own Back or Forward.
    const traversal = this.expected !== route;
    if (traversal) this.moves += 1;
    this.expected = null;
    const next = route === "ai" ? page : route;
    this.set({
      route,
      previous,
      page: next,
      resume: !traversal && previous === "ai" && sheet() && this.byAssistant,
      assistant: route === "ai" || (this.get().assistant && !sheet()),
      attachment: next === page ? attachment : null,
    });
    const top = traversal || route === "ai" || next === page;
    requestAnimationFrame(() => {
      if (main && this.get().route === route)
        main.scrollTop = top ? (this.scrolls.get(next) ?? 0) : 0;
    });
  }

  go = (
    route: RouteId,
    by: "person" | "assistant" = "person",
    spot: string = route,
  ) => {
    if (by === "person") this.moves += 1;
    if (currentRoute() === route) {
      // Choosing a page again returns to its start. The assistant leaves what is open alone.
      if (by === "person" && location.hash.includes("/")) location.hash = spot;
      return;
    }
    this.expected = route;
    this.byAssistant = by === "assistant";
    location.hash = spot;
  };

  /** Opens the assistant, as a column when there is room and as a page when there is not. */
  ask(attachment = this.get().attachment) {
    this.set({ attachment, assistant: true, resume: false });
    if (sheet()) this.go("ai");
  }

  close() {
    this.set({ assistant: false, resume: false });
    this.leaveFull();
  }

  /** Turns the assistant's full view back into a column beside the page. */
  dock() {
    this.set({ assistant: true });
    this.leaveFull();
  }

  /** Returns to exactly what was open behind the full view. */
  private leaveFull() {
    if (this.get().route === "ai")
      this.go(this.get().page, "person", this.spot);
  }

  /** Replaces the what-if on screen, or clears it. */
  preview(next: Preview | null) {
    const mode = next?.kind ?? this.get().explore;
    delete this.kept[mode];
    this.set({ preview: next, explore: mode });
  }

  /** Switches the kind of what-if. The inputs of the one being left wait for a return. */
  explore(mode: ExploreMode) {
    const { explore, preview } = this.get();
    if (mode === explore) return;
    if (preview) this.kept[explore] = preview;
    this.set({ explore: mode, preview: this.kept[mode] ?? null });
  }

  private async open(route: RouteId) {
    this.go(route, "assistant");
    return !!(await appears(routeElement(route)));
  }

  /** Opens a page and brings one part of it into view. True only once that part is on screen. */
  private async arrive(route: RouteId, part: ElementId) {
    if (!(await this.open(route))) return false;
    const target = await appears(control(part));
    if (target) centre(target);
    return !!target;
  }

  /** The person asked to see a control, from a card or a menu. */
  show(element: ElementId, entity: string | null = null) {
    this.moves += 1;
    const { route } = ELEMENTS[element];
    void this.perform(
      { kind: "focus_element", id: element, route, element, entity },
      0,
    );
  }

  /** Carries out one validated request and reports whether it really happened. */
  async perform(intent: Intent | Pointing, revision: number): Promise<boolean> {
    switch (intent.kind) {
      case "navigate":
        return this.open(intent.route);
      case "focus_element": {
        if (ELEMENTS[intent.element]?.route !== intent.route) return false;
        if (!(await this.open(intent.route))) return false;
        const mode = modeOf[intent.element];
        if (mode) this.explore(mode);
        const part = partOf[intent.element];
        if (part) this.set({ sources: part });
        // The rules and prices belong to the form, which a finished test hides.
        if (intent.route === "lab" && intent.element !== "lab.result")
          this.set({ wanted: {} });
        if (intent.element === "ai.threads")
          this.set({ listed: this.get().listed + 1 });
        const target = await appears(control(intent.element, intent.entity));
        if (target) spotlight(target);
        return !!target;
      }
      case "select_view":
        this.set({ view: intent.view });
        return this.arrive("overview", "overview.allocation");
      case "show_scenario":
        if (intent.revision !== revision) return false;
        this.preview(intent.inputs);
        return this.arrive("scenario", boardOf[intent.inputs.kind]);
      case "clear_scenario":
        this.preview(null);
        return true;
      case "show_test":
        return this.showTest(intent);
      case "draft_test":
        return this.draftTest(intent);
      case "draft_order":
        return this.draftOrder(intent);
      case "draft_records":
        return this.draftRecords(intent);
    }
  }

  private async showTest({ run, line, date, falls }: IntentOf<"show_test">) {
    const before = this.get().result;
    this.set({
      // Moving to another line of the same test keeps the day being looked at.
      result: {
        run,
        line,
        date: date ?? (before?.run === run ? before.date : undefined),
        falls,
      },
      testing: false,
    });
    if (!(await this.open("lab"))) return false;
    // The chart names its test only once that test's full record is drawn.
    const chart = await appears(() => {
      const drawn = control("lab.result")();
      return drawn?.dataset.run === run ? drawn : undefined;
    });
    if (chart) centre(chart);
    return !!chart;
  }

  /** Fills in the test form. True once the form is on screen with these settings in it. */
  private async draftTest(intent: IntentOf<"draft_test">) {
    const wanted: Partial<TestDraft> = {
      ...(intent.rule && { rule: intent.rule }),
      ...(intent.money && { money: intent.money }),
      ...(intent.fee_pct && { fee: intent.fee_pct }),
      ...(intent.gap_pct && { gap: intent.gap_pct }),
      ...(intent.cadence && { cadence: intent.cadence }),
    };
    this.set({ wanted });
    const form =
      (await this.open("lab")) &&
      (await appears(() =>
        this.get().wanted ? undefined : control("lab.compare")(),
      ));
    if (!form) {
      this.set({ wanted: null });
      return false;
    }
    const fields = Object.keys(wanted).flatMap(
      (name) => form.querySelector<HTMLElement>(`[data-field="${name}"]`) ?? [],
    );
    // The first change is shown last, so that is where the page comes to rest.
    for (const field of fields.length ? fields.reverse() : [form])
      spotlight(field);
    return true;
  }

  /** Fills in the records form. True once the form has taken what was asked for. */
  private async draftRecords(intent: IntentOf<"draft_records">) {
    const { instrument, units, cash } = intent;
    this.set({
      sources: "records",
      typed: {
        isin: instrument?.replace(/^ISIN:/, "") ?? "",
        units: units ?? "",
        cash: cash?.replace(/\.00$/, "") ?? "",
      },
    });
    const form =
      (await this.open("sources")) &&
      (await appears(() =>
        this.get().typed ? undefined : control("sources.add")(),
      ));
    if (!form) {
      this.set({ typed: null });
      return false;
    }
    // The form waits, filled in, behind a review that is still open.
    const fields = form.querySelector<HTMLElement>(".entries");
    if (!fields?.getClientRects().length) return false;
    spotlight(form);
    return true;
  }

  /** Fills in the practice order. Placing it is always the person's own step. */
  private async draftOrder(intent: IntentOf<"draft_order">) {
    const { order, practice } = this.get();
    const { account, side, instrument, units, outcome } = intent;
    this.set({
      practice: practice?.account === account ? practice : { account },
      order: {
        side,
        instrument,
        units: units ?? "",
        outcome: outcome ?? order.outcome,
      },
    });
    if (!(await this.open("paper"))) return false;
    const form = await appears(() => {
      const drawn = control("paper.order")();
      return drawn?.dataset.account === account ? drawn : undefined;
    });
    if (form) spotlight(form);
    return !!form;
  }
}

/** Below this width the assistant takes the whole screen instead of a column. */
const narrow = "(max-width: 899px)";
export const sheet = () => matchMedia(narrow).matches;
export const sheetQuery = narrow;

export const dockWidth = {
  read: () => {
    const value = Number(saved.read("kosh:dock-width"));
    return value >= DOCK.min && value <= DOCK.max ? value : DOCK.initial;
  },
  write: (value: number) => saved.write("kosh:dock-width", String(value)),
};

export const workspace = new Workspace();
