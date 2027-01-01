import { saved } from "../app/store";
import { requestId } from "../shared/api";
import type { State } from "../shared/types";

export type Entry = State["journal"][number];

/** What is being written. It stays in this browser tab until it is saved or discarded. */
export type Draft = {
  title: string;
  text: string;
  tags: string;
  /** The saved version these changes started from. */
  revision: number;
  /** Sent with a new entry, so that sending it twice stores it once. */
  request: string;
  /** What to keep with a new entry. */
  goal: string;
  test: string;
  figures: boolean;
};

export const LONGEST = 4000;
const TAGS = 8;
const TAG_LENGTH = 30;

const prefix = (book: string) => `kosh:journal:${book}:`;
const keyOf = (book: string, entry?: Entry) =>
  prefix(book) + (entry?.id ?? "new");

export const blank = (entry?: Entry): Draft => ({
  title: entry?.title ?? "",
  text: entry?.text ?? "",
  tags: entry?.tags?.join(", ") ?? "",
  revision: entry?.revision ?? 0,
  request: requestId(),
  goal: "",
  test: "",
  figures: false,
});

export const tagsOf = (draft: Draft) => [
  ...new Set(
    draft.tags
      .split(",")
      .map((tag) => tag.trim())
      .filter(Boolean),
  ),
];

export function tagProblem(tags: string[]) {
  if (tags.length > TAGS) return `Use up to ${TAGS} tags.`;
  const long = tags.find((tag) => tag.length > TAG_LENGTH);
  return long
    ? `“${long.slice(0, TAG_LENGTH)}…” is too long. Tags can have ${TAG_LENGTH} characters.`
    : "";
}

/** Whether a saved entry already says exactly what this draft says. */
export const matches = (entry: Entry, draft: Draft) =>
  entry.title === draft.title.trim() &&
  entry.text === draft.text &&
  JSON.stringify(entry.tags ?? []) === JSON.stringify(tagsOf(draft));

export const isWritten = ({ title, text, tags }: Draft) =>
  !!(title.trim() || text.trim() || tags.trim());

export function readDraft(book: string, entry?: Entry): Draft {
  const fresh = blank(entry);
  try {
    const kept = JSON.parse(saved.read(keyOf(book, entry), "session") ?? "{}");
    // Only fields of the expected kind are used, so a damaged copy can't break the page.
    return Object.fromEntries(
      Object.entries(fresh).map(([field, value]) => [
        field,
        typeof kept[field] === typeof value ? kept[field] : value,
      ]),
    ) as Draft;
  } catch {
    return fresh;
  }
}

/** Keeps a draft, or drops it when there is nothing left to keep. False if the browser refused. */
export function keepDraft(
  book: string,
  entry: Entry | undefined,
  draft: Draft | null,
) {
  const worth = draft && (entry ? !matches(entry, draft) : isWritten(draft));
  return saved.write(
    keyOf(book, entry),
    worth ? JSON.stringify(draft) : null,
    "session",
  );
}

export const hasDraft = (book: string, entry?: Entry) =>
  saved.read(keyOf(book, entry), "session") !== null;

/** An entry deleted in another window must not live on as an unsaved copy in this one. */
export function dropOrphans(book: string, entries: Entry[]) {
  const known = new Set(
    [keyOf(book)].concat(entries.map((e) => keyOf(book, e))),
  );
  for (const key of saved.keys("session"))
    if (key.startsWith(prefix(book)) && !known.has(key))
      saved.write(key, null, "session");
}
