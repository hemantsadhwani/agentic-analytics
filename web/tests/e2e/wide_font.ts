// Every test also runs with a wide font (the project "wide-font" in playwright.config.ts). The page uses the
// computer's own font, and on Linux that one is about a fifth wider than on Windows. A layout that holds only
// with narrow letters fails here, on any computer.
import path from "node:path";
import { test, type Page } from "@playwright/test";

export const isWide = () => test.info().project.name === "wide-font";

/** Draws the page with wide letters, in the project that asks for it. Both fonts are equally wide: Verdana is on
 *  Windows and macOS, DejaVu Sans on Linux. */
export async function widenLetters(page: Page) {
  if (!isWide()) return;
  await page.addInitScript(() => {
    const widen = () => {
      if (!document.body) return false;
      document.body.style.fontFamily = 'Verdana, "DejaVu Sans", sans-serif';
      return true;
    };
    const watcher = new MutationObserver(() => widen() && watcher.disconnect());
    if (!widen()) watcher.observe(document, { childList: true, subtree: true });
  });
}

/** Where a test puts its pictures: web/screenshots/<folder>, or a folder of their own for the wide font. */
export const pictureFolder = (folder: string) => path.resolve(import.meta.dirname, "../../screenshots", isWide() ? "wide-font" : "", folder);
