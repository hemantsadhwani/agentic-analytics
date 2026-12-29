import "@testing-library/jest-dom/vitest";
import { afterEach } from "vitest";
import { cleanup } from "@testing-library/react";

afterEach(() => cleanup());

// jsdom has no layout: give Recharts' ResponsiveContainer a size observer that reports one.
class RO {
  cb: ResizeObserverCallback;
  constructor(cb: ResizeObserverCallback) {
    this.cb = cb;
  }
  observe(target: Element) {
    queueMicrotask(() => this.cb([{ target, contentRect: { width: 640, height: 320 } } as unknown as ResizeObserverEntry], this as unknown as ResizeObserver));
  }
  unobserve() {}
  disconnect() {}
}
globalThis.ResizeObserver ??= RO as unknown as typeof ResizeObserver;
window.matchMedia ??= ((q: string) => ({
  matches: false,
  media: q,
  onchange: null,
  addEventListener() {},
  removeEventListener() {},
  addListener() {},
  removeListener() {},
  dispatchEvent: () => false,
})) as unknown as typeof window.matchMedia;
Element.prototype.scrollIntoView ??= function () {};
window.scrollTo = () => {}; // jsdom has the name but only prints "Not implemented"

// ...and the chart container a size, since jsdom lays nothing out (Recharts reads it to draw).
// Only the container: a legend that measured 640x320 would leave no room for the plot.
const SIZE = { width: 640, height: 320 };
const sized = (el: Element) => el.classList.contains("recharts-responsive-container") || el.getAttribute("data-slot") === "chart";
const dim = (el: Element, k: "width" | "height") => (sized(el) ? SIZE[k] : 0);
for (const prop of ["offsetWidth", "clientWidth"] as const)
  Object.defineProperty(HTMLElement.prototype, prop, { configurable: true, get(this: HTMLElement) { return dim(this, "width"); } });
for (const prop of ["offsetHeight", "clientHeight"] as const)
  Object.defineProperty(HTMLElement.prototype, prop, { configurable: true, get(this: HTMLElement) { return dim(this, "height"); } });
HTMLElement.prototype.getBoundingClientRect = function (this: HTMLElement) {
  const width = dim(this, "width");
  const height = dim(this, "height");
  return { x: 0, y: 0, top: 0, left: 0, right: width, bottom: height, width, height, toJSON() {} } as DOMRect;
};
