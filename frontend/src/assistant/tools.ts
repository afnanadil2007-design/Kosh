import { createContext, useContext } from "react";
import type { ElementId, Preview } from "../app/routes";
import type { WorkspaceResult } from "../app/workspace";
import type { Plan, State } from "../shared/types";

/** What a card may do. Every entry is a direct action by the person, not by the model. */
export type CardTools = {
  state: State;
  ask: (question: string) => void;
  show: (element: ElementId) => void;
  explore: (inputs: Preview) => void;
  inspect: (instrument: string) => void;
  openTest: (result: WorkspaceResult) => void;
  /** Opens the plan review. Nothing is saved until the person confirms there. */
  revise: (change: Partial<Plan>) => void;
};

const Tools = createContext<CardTools | null>(null);
export const CardToolsProvider = Tools.Provider;
export function useCardTools() {
  const tools = useContext(Tools);
  if (!tools) throw new Error("Cards need CardToolsProvider");
  return tools;
}
