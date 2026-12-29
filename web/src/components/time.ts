// Times from the service, in words and always in UTC. A text that is no time is shown as it came.
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const twoDigits = (n: number) => String(n).padStart(2, "0");

function inWords(iso: string, words: (at: Date) => string): string {
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? iso : words(at);
}
const day = (at: Date) => `${at.getUTCDate()} ${MONTHS[at.getUTCMonth()]}`;
const clock = (at: Date) => `${twoDigits(at.getUTCHours())}:${twoDigits(at.getUTCMinutes())} UTC`;

/** "17 Dec, 09:15 UTC": for the last hours, where the year is clear. */
export const utcTime = (iso: string) => inWords(iso, (at) => `${day(at)}, ${clock(at)}`);

/** "17 Dec 2026, 09:15 UTC": for a record that is kept. */
export const utcDateTime = (iso: string) => inWords(iso, (at) => `${day(at)} ${at.getUTCFullYear()}, ${clock(at)}`);

/** "17 Dec 2026". */
export const utcDate = (iso: string) => inWords(iso, (at) => `${day(at)} ${at.getUTCFullYear()}`);
