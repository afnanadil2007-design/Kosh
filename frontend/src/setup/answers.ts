import type { Profile } from "../shared/types";

type Options<K extends keyof Profile> = [NonNullable<Profile[K]>, string][];

/** What a person can answer. Setup asks these once, and Settings lets them change their mind. */
export const DEPTHS: [Profile["depth"], string, string][] = [
  [
    "beginner",
    "I’m new to investing",
    "You get the result, and one sentence on why it comes out that way.",
  ],
  ["familiar", "I know the basics", "You get just the result."],
  [
    "detailed",
    "Show me the workings",
    "You get the result and the calculation behind it.",
  ],
];
export const PURPOSES: Options<"purpose"> = [
  ["wealth", "Long-term savings"],
  ["education", "Education"],
  ["home", "A home"],
  ["retirement", "Retirement"],
  ["understand", "Understanding what I own"],
  ["trading", "Learning about strategies"],
  ["other", "Something else"],
  ["unsure", "Not sure yet"],
];
export const CONTRIBUTIONS: Options<"contribution"> = [
  ["regular", "Every month"],
  ["irregular", "Now and then"],
  ["none", "No"],
  ["unsure", "Not sure"],
];
export const CASH_USES: Options<"liquidity"> = [
  ["available", "Yes, some"],
  ["separate", "No, keep it apart"],
  ["unsure", "Not sure"],
];
export const READINGS: Options<"interests"> = [
  ["diversification", "Spreading money out"],
  ["liquidity", "Getting money when I need it"],
  ["costs", "Fees and costs"],
];

const named = (options: readonly (readonly [string, string, ...string[]])[]) =>
  Object.fromEntries(options) as Record<string, string>;
const depths = named(DEPTHS.map(([key, title]) => [key, title] as const));
const purposes = named(PURPOSES);
const contributions = named(CONTRIBUTIONS);
const cash = named(CASH_USES);
const readings = named(READINGS);

export type Difference = { label: string; before: string; after: string };

const purpose = (profile: Profile) =>
  (profile.purpose === "other" && profile.custom_purpose?.trim()) ||
  purposes[profile.purpose]!;

/** Every answer that differs, in the words the person chose from. */
export function differences(before: Profile, after: Profile): Difference[] {
  const rows: [string, string, string][] = [
    ["Explanations", depths[before.depth]!, depths[after.depth]!],
    ["Purpose", purpose(before), purpose(after)],
    [
      "Adding money",
      contributions[before.contribution]!,
      contributions[after.contribution]!,
    ],
    ["Cash for a goal", cash[before.liquidity]!, cash[after.liquidity]!],
    ["Reading first", readings[before.interests]!, readings[after.interests]!],
    ["Your note", before.note.trim() || "None", after.note.trim() || "None"],
  ];
  return rows
    .filter(([, old, next]) => old !== next)
    .map(([label, old, next]) => ({ label, before: old, after: next }));
}
