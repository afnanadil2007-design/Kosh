import { useEffect, useRef, type MouseEvent } from "react";
import { Ellipsis } from "lucide-react";
import { useGlide } from "../ui/motion";
import { Mark } from "./Mark";
import { ROUTES, type RouteId } from "./routes";
import { ThemeToggle } from "./ThemeToggle";
import { useStore } from "./store";
import { workspace } from "./workspace";

const main: RouteId[] = ["overview", "scenario", "lab", "journal", "ai"];
const more: RouteId[] = ["paper", "sources", "profile"];

function NavLink({
  route,
  short = false,
  onGo,
}: {
  route: RouteId;
  short?: boolean;
  onGo?: () => void;
}) {
  const { route: current } = useStore(workspace);
  const { title, short: brief, icon: Icon } = ROUTES[route];
  return (
    <a
      href={`#${route}`}
      title={title}
      aria-current={current === route ? "page" : undefined}
      onClick={(event: MouseEvent) => {
        // Opening in a new tab stays the browser's business.
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey)
          return;
        event.preventDefault();
        onGo?.();
        workspace.go(route);
      }}
    >
      <Icon size={19} strokeWidth={1.8} aria-hidden="true" />
      <span>{short ? brief : title}</span>
    </a>
  );
}

export function Rail({ sample }: { sample: boolean }) {
  const { route } = useStore(workspace);
  const list = useGlide<HTMLDivElement>("[aria-current]", route);
  return (
    <nav className="rail" aria-label="Main navigation">
      <a className="wordmark" href="#overview" aria-label="Kosh, overview">
        <Mark />
        <span>Kosh</span>
      </a>
      <div className="rail-nav" ref={list}>
        <div className="rail-links">
          {main.map((route) => (
            <NavLink key={route} route={route} />
          ))}
        </div>
        <div className="rail-links rail-more">
          {more.map((route) => (
            <NavLink key={route} route={route} />
          ))}
        </div>
      </div>
      <div className="rail-foot">
        <span>
          <strong>{sample ? "Sample book" : "Your book"}</strong>
          <small>{sample ? "Fictional records" : "On this computer"}</small>
        </span>
        <ThemeToggle />
      </div>
    </nav>
  );
}

export function TabBar() {
  const { route } = useStore(workspace);
  const menu = useRef<HTMLDetailsElement>(null);
  const close = () => {
    if (menu.current) menu.current.open = false;
  };
  useEffect(() => {
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !menu.current?.contains(event.target))
        close();
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, []);
  const hidden: RouteId[] = ["journal", ...more];
  return (
    <nav className="tabbar" aria-label="Main navigation">
      <NavLink route="overview" short />
      <NavLink route="scenario" short />
      <NavLink route="ai" short />
      <NavLink route="lab" short />
      <details
        ref={menu}
        onKeyDown={(event) => {
          if (event.key !== "Escape") return;
          close();
          menu.current?.querySelector("summary")?.focus();
        }}
      >
        <summary data-current={hidden.includes(route)}>
          <Ellipsis size={19} strokeWidth={1.8} aria-hidden="true" />
          <span>More</span>
        </summary>
        <div className="popover">
          {hidden.map((item) => (
            <NavLink key={item} route={item} onGo={close} />
          ))}
        </div>
      </details>
    </nav>
  );
}
