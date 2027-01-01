import { useLayoutEffect, useRef } from "react";

/** Whether the person asked their device for less movement. Read when needed, as it can change. */
export const still = () =>
  matchMedia("(prefers-reduced-motion: reduce)").matches;

/**
 * Keeps one highlight behind the current item of a list, so it travels there when the choice
 * changes. The list draws it from --at-x, --at-y, --at-w and --at-h. It doesn't move on arrival.
 */
export function useGlide<T extends HTMLElement>(
  current: string,
  chosen: string,
) {
  const list = useRef<T>(null);
  useLayoutEffect(() => {
    const box = list.current;
    if (!box) return;
    const place = () => {
      const item = box.querySelector<HTMLElement>(current);
      box.dataset.glide = item?.offsetWidth ? "on" : "off";
      if (!item) return;
      box.style.setProperty("--at-x", `${item.offsetLeft}px`);
      box.style.setProperty("--at-y", `${item.offsetTop}px`);
      box.style.setProperty("--at-w", `${item.offsetWidth}px`);
      box.style.setProperty("--at-h", `${item.offsetHeight}px`);
    };
    place();
    const size = new ResizeObserver(place);
    size.observe(box);
    return () => size.disconnect();
  }, [current, chosen]);
  return list;
}

/** Fades from one look of the whole page to the next. Without support it changes at once. */
export function crossfade(change: () => void) {
  if (still() || document.hidden || !("startViewTransition" in document))
    return change();
  const { finished } = document.startViewTransition(change);
  // A second change skips the first one's fade, which is not a problem to report.
  finished.catch(() => undefined);
}

/** Plays a dialog out before it is removed. */
export async function leave(dialog: HTMLDialogElement | null) {
  if (!dialog || still()) return;
  const options = {
    duration: 120,
    easing: "ease-in",
    fill: "forwards",
  } as const;
  dialog.animate({ opacity: 0 }, { ...options, pseudoElement: "::backdrop" });
  await dialog
    .animate({ opacity: 0, transform: "translateY(6px)" }, options)
    .finished.catch(() => undefined);
}
