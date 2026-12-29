// A visitor's session: a random name this browser made for itself. A replay that a visitor starts
// belongs to it, so only this browser sees it. It is no sign-in and says nothing about the person.
const KEY = "tower.session";
let held: string | null = null;

/** This browser's session name: kept while the tab is open, also where storage is blocked. */
export function visitorSession(): string {
  if (held) return held;
  try {
    held = sessionStorage.getItem(KEY) ?? crypto.randomUUID();
    sessionStorage.setItem(KEY, held);
  } catch {
    held ??= crypto.randomUUID();
  }
  return held;
}
