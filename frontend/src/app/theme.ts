import { crossfade } from "../ui/motion";
import { saved, Store } from "./store";

export type Theme = "system" | "light" | "dark";

const system = matchMedia("(prefers-color-scheme: dark)");
const read = (): Theme => {
  const value = saved.read("kosh:theme");
  return value === "light" || value === "dark" ? value : "system";
};
const isDark = (choice: Theme) =>
  choice === "dark" || (choice === "system" && system.matches);

/** The chosen theme. `public/theme.js` applies it once before the first paint. */
class Themes extends Store<{ choice: Theme; dark: boolean }> {
  constructor() {
    super({ choice: read(), dark: isDark(read()) });
    system.addEventListener("change", () => this.apply(this.get().choice));
    window.addEventListener("storage", (event) => {
      if (event.key === "kosh:theme" || event.key === null) this.apply(read());
    });
    this.apply(this.get().choice);
  }

  private apply(choice: Theme) {
    const dark = isDark(choice);
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    this.set({ choice, dark });
  }

  choose = (choice: Theme) => {
    saved.write("kosh:theme", choice === "system" ? null : choice);
    crossfade(() => this.apply(choice));
  };
}

export const theme = new Themes();
