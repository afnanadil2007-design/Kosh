import { useSyncExternalStore } from "react";

/**
 * The address says what is open: `#journal/<entry>` to read, `#journal/<entry>/edit` to change it
 * and `#journal/new` to write. A reload keeps it, and the browser's Back closes it.
 */
export const NEW = "new";

const read = () => location.hash;
function listen(changed: () => void) {
  window.addEventListener("hashchange", changed);
  return () => window.removeEventListener("hashchange", changed);
}

export function usePlace() {
  const [, open = "", mode] = useSyncExternalStore(listen, read).split("/");
  return { open, editing: mode === "edit" };
}

const address = (path: string) => (path ? `#journal/${path}` : "#journal");
/** How many steps the Journal itself has added to the browser's history here. */
const depth = () => Number(history.state?.journal ?? 0);
// The browser stays quiet when a script changes the address this way.
const announce = () => window.dispatchEvent(new HashChangeEvent("hashchange"));

/** Opens something as a step of its own, which Back undoes. */
export function visit(path: string) {
  if (location.hash === address(path)) return;
  history.pushState({ journal: depth() + 1 }, "", address(path));
  announce();
}

/** Shows something else in the same step, such as an entry in place of the form that saved it. */
export function swap(path: string) {
  history.replaceState(history.state, "", address(path));
  announce();
}

/** Goes back to what was open before. After following a link there is no step to undo. */
export function back(path: string) {
  if (depth()) history.back();
  else swap(path);
}

/** Returns to the list of entries, however many were opened on the way. */
export function close() {
  if (depth()) history.go(-depth());
  else swap("");
}
