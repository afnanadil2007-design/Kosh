import type { Goal } from "../shared/types";
import { dateField } from "../ui/format";
import type { Entry } from "./draft";

export type Filter = {
  words: string;
  tag: string;
  from: string;
  until: string;
};
export const EVERYTHING: Filter = { words: "", tag: "", from: "", until: "" };

export const titleOf = (entry: Entry) =>
  entry.title || (entry.text.trim().split(/\r?\n/)[0] ?? "");

export const everyTag = (entries: Entry[]) =>
  [...new Set(entries.flatMap((entry) => entry.tags ?? []))].sort((a, b) =>
    a.localeCompare(b),
  );

export function shows(entry: Entry, { words, tag, from, until }: Filter) {
  const on = dateField(entry.created_at);
  const text = [entry.title, entry.text, ...(entry.tags ?? [])].join(" ");
  return (
    (!from || on >= from) &&
    (!until || on <= until) &&
    (!tag || !!entry.tags?.includes(tag)) &&
    text.toLowerCase().includes(words.trim().toLowerCase())
  );
}

type Moment = { at: string; entry?: Entry; goal?: Goal };

/** Entries and goal changes in one line of time, newest first. */
export function timeline(entries: Entry[], goals: Goal[]): Moment[] {
  return [
    ...entries.map((entry) => ({ at: entry.created_at, entry })),
    ...goals.map((goal) => ({ at: goal.approved_at ?? goal.created_at, goal })),
  ].sort((a, b) => Date.parse(b.at) - Date.parse(a.at));
}
