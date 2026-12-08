// Light, dark, or the system's choice. The choice (not a secret) is kept in localStorage;
// applied by main.tsx before the first render, since an inline script is not allowed.
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

export type ThemeChoice = "light" | "dark" | "system";
const KEY = "aref.theme";
const QUERY = "(prefers-color-scheme: dark)";

export function readChoice(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    return v === "light" || v === "dark" ? v : "system";
  } catch {
    return "system";
  }
}

const systemDark = () => !!window.matchMedia?.(QUERY).matches;

export function applyTheme(choice: ThemeChoice = readChoice()) {
  const dark = choice === "dark" || (choice === "system" && systemDark());
  document.documentElement.classList.toggle("dark", dark);
  return dark;
}

function subscribe(cb: () => void) {
  const mq = window.matchMedia?.(QUERY);
  mq?.addEventListener("change", cb);
  return () => mq?.removeEventListener("change", cb);
}

export function useTheme() {
  const [choice, setChoice] = useState<ThemeChoice>(readChoice);
  const sys = useSyncExternalStore(subscribe, systemDark, () => false);
  const dark = choice === "dark" || (choice === "system" && sys);
  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
  }, [dark]);
  const toggle = useCallback(() => {
    const next: ThemeChoice = dark ? "light" : "dark";
    try {
      localStorage.setItem(KEY, next);
    } catch {
      /* private mode: the choice lasts for this page only */
    }
    setChoice(next);
  }, [dark]);
  return { dark, toggle };
}
