import type { Profile } from "../shared/types";

/** What a goal starts out being called, for the reasons to be here that point to one. */
export const GOAL_NAMES: Partial<Record<Profile["purpose"], string>> = {
  wealth: "Long-term savings",
  education: "Education",
  home: "A home",
  retirement: "Retirement",
};
export const UNNAMED = "My investment goal";
