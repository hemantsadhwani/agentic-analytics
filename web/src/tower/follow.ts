// The view follows the work: when a case opens or its step at work changes or grows, that step is brought on
// screen together with the case's heading, and with as much of the page above it as fits.
import { useEffect, type RefObject } from "react";

/** After a person scrolls or unfolds something, the page keeps still for this long. */
const HANDS_OFF_MS = 5000;
const MARGIN = 12;
const SCROLL_KEYS = new Set(["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "]);

let lastHand = -Infinity;
/** A person moved the page, or changed its height, themselves. */
export const noteHand = () => {
  lastHand = performance.now();
};
const noteKey = (event: KeyboardEvent) => {
  const inControl = event.target instanceof HTMLElement && event.target.matches("input, textarea, button"); // typing, or Space on a button
  if (SCROLL_KEYS.has(event.key) && !inControl) noteHand();
};
const noteScrollbar = (event: MouseEvent) => {
  if (event.target === document.documentElement) noteHand();
};

type Places = { stops: number[]; top: number; bottom: number; /** the bottom of what should be seen too, if it fits */ alsoBottom: number };

/** Where the page should scroll to. All places are measured from the top of the page.
 *  `stops` are the places where the view may begin, from the top down; the last one is the case's heading.
 *  The first stop from which the whole step is on screen wins. A step too tall for that shows from its top. */
export function targetOf({ stops, top, bottom, alsoBottom }: Places, screenHeight: number): number {
  const showing = (end: number) => stops.find((stop) => stop >= end - screenHeight);
  return showing(alsoBottom) ?? showing(bottom) ?? Math.min(bottom - screenHeight, top);
}

/** How much of the top the sticky header covers. It takes more than one line on a narrow window. */
function headerHeight(): number {
  const padding = parseFloat(getComputedStyle(document.documentElement).scrollPaddingTop) || 0;
  const header = document.querySelector("header")?.getBoundingClientRect().height ?? 0;
  return Math.max(padding, header + 7);
}

/** Scrolls to the step at work inside `root`, unless it and the heading are on screen already and nothing above
 *  them is cut in half. */
function bringIntoView(root: HTMLElement, behavior: ScrollBehavior) {
  const step = root.querySelector("[data-current=true]")?.getBoundingClientRect();
  if (!step) return;
  const end = root.querySelector("[data-also=true]")?.getBoundingClientRect().bottom ?? step.bottom;
  const underHeader = headerHeight();
  const place = (top: number) => top + window.scrollY - underHeader;
  const stops = [...document.querySelectorAll("[data-stop]")].map((stop) => place(stop.getBoundingClientRect().top));
  const seen = root.getBoundingClientRect().top >= underHeader && end <= window.innerHeight;
  const atStop = window.scrollY === 0 || stops.some((stop) => Math.abs(stop - window.scrollY) < 2);
  if (seen && atStop) return;
  const below = (bottom: number) => bottom + window.scrollY + MARGIN;
  const target = targetOf({ stops, top: place(step.top), bottom: below(step.bottom), alsoBottom: below(end) }, window.innerHeight);
  window.scrollTo({ top: Math.max(0, target), behavior });
}

/** Keeps the step at work of the case in `root` on screen. `fromOpening`: also move when the case has just opened.
 *  With reduced motion, the only move is a jump at the opening. */
export function useFollow(root: RefObject<HTMLElement | null>, fromOpening: boolean) {
  useEffect(() => {
    window.addEventListener("wheel", noteHand, { passive: true });
    window.addEventListener("touchmove", noteHand, { passive: true });
    window.addEventListener("keydown", noteKey);
    window.addEventListener("mousedown", noteScrollbar);
    return () => {
      window.removeEventListener("wheel", noteHand);
      window.removeEventListener("touchmove", noteHand);
      window.removeEventListener("keydown", noteKey);
      window.removeEventListener("mousedown", noteScrollbar);
    };
  }, []);

  useEffect(() => {
    const element = root.current;
    if (!element) return;
    let opening = true;
    const follow = () => {
      const first = opening;
      opening = false;
      const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      if ((first && !fromOpening) || (still && !first)) return;
      if (performance.now() - lastHand < HANDS_OFF_MS) return;
      bringIntoView(element, still ? "instant" : "smooth");
    };
    // The observer reports once at the start, then whenever a step opens, folds or grows.
    const watcher = new ResizeObserver(follow);
    watcher.observe(element);
    return () => watcher.disconnect();
  }, [root, fromOpening]);
}
