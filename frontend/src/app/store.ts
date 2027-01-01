import { useSyncExternalStore } from "react";

/** State that must outlive any one component, such as a running question. */
export class Store<T extends object> {
  private value: T;
  private listeners = new Set<() => void>();

  constructor(initial: T) {
    this.value = initial;
  }
  get = () => this.value;
  set(change: Partial<T>) {
    this.value = { ...this.value, ...change };
    for (const listener of this.listeners) listener();
  }
  subscribe = (listener: () => void) => {
    this.listeners.add(listener);
    return () => void this.listeners.delete(listener);
  };
}

export function useStore<T extends object>(store: Store<T>): T {
  return useSyncExternalStore(store.subscribe, store.get);
}

/** Browser storage is optional. Without it, a choice still lasts for the visit. */
export const saved = {
  read(key: string, area: "local" | "session" = "local") {
    try {
      return (area === "local" ? localStorage : sessionStorage).getItem(key);
    } catch {
      return null;
    }
  },
  /** False if the browser refused to store it. */
  write(
    key: string,
    value: string | null,
    area: "local" | "session" = "local",
  ) {
    try {
      const target = area === "local" ? localStorage : sessionStorage;
      if (value) target.setItem(key, value);
      else target.removeItem(key);
      return true;
    } catch {
      return false;
    }
  },
  keys(area: "local" | "session" = "local") {
    try {
      return Object.keys(area === "local" ? localStorage : sessionStorage);
    } catch {
      return [];
    }
  },
};
