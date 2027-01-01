import {
  BookOpen,
  Compass,
  Database,
  FlaskConical,
  MessageCircle,
  ReceiptText,
  Settings2,
  SlidersHorizontal,
  type LucideIcon,
} from "lucide-react";
import type { components } from "../schema";

type Schema = components["schemas"];
export type Intent = NonNullable<Schema["AskEvent"]["intent"]>;
/** Pointing at a control from a page, which may also name one the assistant can't. */
export type Pointing = Omit<
  Extract<Intent, { kind: "focus_element" }>,
  "element"
> & { element: ElementId };
export type Card = NonNullable<Schema["AskEvent"]["card"]>;
export type RouteId = Schema["Navigate"]["route"];
/** Every control the assistant may point at, and one that only the pages point at. */
export type ElementId = Schema["FocusElement"]["element"] | "profile.news";
export type ViewId = Schema["SelectView"]["view"];
export type Preview =
  | Schema["PriceInputs"]
  | Schema["GoalInputs"]
  | Schema["MixInputs"];

type Route = {
  title: string;
  /** Used where space is tight, such as the phone navigation bar. */
  short: string;
  icon: LucideIcon;
  /** Questions this page can answer without a hosted model. */
  prompts: string[];
};

/** Better first questions for Strategy Studio once it has a finished test to talk about. */
export const TESTED_PROMPTS = [
  "Walk me through this result",
  "Why did it end up different from holding?",
  "What if the fee was 0.2%?",
];

/**
 * The generated types make both registries exhaustive: adding a page or a control on the server
 * without describing it here fails the type check.
 */
export const ROUTES: Record<RouteId, Route> = {
  overview: {
    title: "Overview",
    short: "Overview",
    icon: Compass,
    prompts: [
      "What can I do here?",
      "What is my largest investment?",
      "What if my largest investment fell 10%?",
    ],
  },
  scenario: {
    title: "Explore",
    short: "Explore",
    icon: SlidersHorizontal,
    prompts: [
      "What can I do here?",
      "Give me a simple example",
      "What if my largest investment fell 10%?",
    ],
  },
  lab: {
    title: "Strategy Studio",
    short: "Studio",
    icon: FlaskConical,
    prompts: ["What can I do here?", "Give me a simple example", "Test a rule"],
  },
  journal: {
    title: "Journal",
    short: "Journal",
    icon: BookOpen,
    prompts: ["What can I do here?", "Can you read my Journal?"],
  },
  ai: {
    title: "Kosh AI",
    short: "Ask Kosh",
    icon: MessageCircle,
    prompts: [
      "How is my portfolio doing?",
      "What is a mutual fund?",
      "Take me to Strategy Studio",
    ],
  },
  paper: {
    title: "Paper Practice",
    short: "Practice",
    icon: ReceiptText,
    prompts: [
      "What can I do here?",
      "How much pretend money is left?",
      "What would 10 units cost?",
    ],
  },
  sources: {
    title: "Sources",
    short: "Sources",
    icon: Database,
    prompts: ["What can I do here?", "What information is missing?"],
  },
  profile: {
    title: "Settings",
    short: "Settings",
    icon: Settings2,
    prompts: [
      "What can I do here?",
      "Is AI turned on?",
      "What do you remember about me?",
    ],
  },
};

/** Controls the assistant may point at, marked in the page with `data-focus`. */
export const ELEMENTS: Record<ElementId, { route: RouteId; label: string }> = {
  "overview.value": { route: "overview", label: "Portfolio value" },
  "overview.allocation": { route: "overview", label: "Allocation" },
  "overview.goal": { route: "overview", label: "Your goal" },
  "overview.brief": { route: "overview", label: "Market brief" },
  "explore.prices": { route: "scenario", label: "Price changes" },
  "explore.mix": { route: "scenario", label: "Mix" },
  "explore.goal": { route: "scenario", label: "Goal path" },
  "lab.compare": { route: "lab", label: "Test settings" },
  "lab.rules": { route: "lab", label: "Rule editor" },
  "lab.prices": { route: "lab", label: "Price history" },
  "lab.result": { route: "lab", label: "Test result" },
  "journal.compose": { route: "journal", label: "New entry" },
  "sources.add": { route: "sources", label: "Add records" },
  "sources.records": { route: "sources", label: "In your book" },
  "sources.documents": { route: "sources", label: "Documents" },
  "sources.research": { route: "sources", label: "Research" },
  "paper.account": { route: "paper", label: "Practice account" },
  "paper.order": { route: "paper", label: "Practice order" },
  "paper.orders": { route: "paper", label: "Your practice orders" },
  "profile.preferences": { route: "profile", label: "Your answers" },
  "profile.memory": { route: "profile", label: "What Kosh remembers" },
  "profile.ai": { route: "profile", label: "AI connection" },
  "profile.news": { route: "profile", label: "News connection" },
  "profile.appearance": { route: "profile", label: "Appearance" },
  "ai.threads": { route: "ai", label: "Conversations" },
};

export const isRoute = (value: string): value is RouteId =>
  Object.hasOwn(ROUTES, value);

/**
 * Whether a requested action names a page and a control that exist here. The type only describes
 * what the server should send, so this is checked when it arrives.
 */
export function isKnownIntent(intent: Intent): boolean {
  if (intent.kind === "focus_element")
    return (
      Object.hasOwn(ELEMENTS, intent.element) &&
      ELEMENTS[intent.element].route === intent.route
    );
  return intent.kind !== "navigate" || isRoute(intent.route);
}

/** The page the address names. A page may add its own part after a slash, as the Journal does. */
export function currentRoute(): RouteId {
  const [name = ""] = location.hash.slice(1).split("/");
  return isRoute(name) ? name : "overview";
}
