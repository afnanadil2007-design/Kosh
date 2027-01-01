import { Moon, Sun } from "lucide-react";
import { useStore } from "./store";
import { theme } from "./theme";

/** A quick switch between light and dark. Settings can also follow the device. */
export function ThemeToggle() {
  const { dark } = useStore(theme);
  const action = dark ? "Switch to light mode" : "Switch to dark mode";
  const Icon = dark ? Sun : Moon;
  return (
    <button
      type="button"
      className="icon-button"
      aria-label={action}
      title={action}
      onClick={() => theme.choose(dark ? "light" : "dark")}
    >
      <Icon size={18} aria-hidden="true" />
    </button>
  );
}
