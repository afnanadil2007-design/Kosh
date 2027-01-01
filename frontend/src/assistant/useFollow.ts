import { useCallback, useLayoutEffect, useRef, useState } from "react";

const NEAR = 24;

/**
 * Keeps a growing transcript at its end until the person scrolls up. It watches size, not
 * messages, so a card or image that grows late is followed too. A thread with nothing in it yet is
 * a page to read, so it starts at the top.
 */
export function useFollow(thread: string, blank: boolean) {
  const view = useRef<HTMLDivElement>(null);
  const body = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const [away, setAway] = useState(false);

  const follow = useCallback(() => {
    following.current = true;
    setAway(false);
    if (view.current)
      view.current.scrollTop = blank ? 0 : view.current.scrollHeight;
  }, [blank]);

  useLayoutEffect(() => {
    const box = view.current;
    const content = body.current;
    if (!box || !content) return;
    const gap = () => box.scrollHeight - box.clientHeight - box.scrollTop;
    let last = box.scrollTop;
    const pin = () => {
      if (!following.current || blank) return;
      box.scrollTop = box.scrollHeight;
      last = box.scrollTop;
    };
    const scrolled = () => {
      if (blank) return;
      // Growing content also moves the end away, so only an upward scroll counts as leaving.
      if (box.scrollTop < last - 1 && gap() > NEAR) {
        following.current = false;
        setAway(true);
      } else if (gap() <= NEAR) {
        following.current = true;
        setAway(false);
      }
      last = box.scrollTop;
    };
    const size = new ResizeObserver(pin);
    size.observe(content);
    size.observe(box);
    box.addEventListener("scroll", scrolled, { passive: true });
    return () => {
      size.disconnect();
      box.removeEventListener("scroll", scrolled);
    };
  }, [blank]);
  useLayoutEffect(follow, [follow, thread]);

  return { view, body, away, follow };
}
