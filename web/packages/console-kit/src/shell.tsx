// The frame every page sits in: a skip link, the sticky header (brand, environment, links, theme
// button) and the footer. The console passes its own links and words; the look is the same.
import type { ReactNode } from "react";
import { Moon, Sun } from "lucide-react";
import { Logo } from "./brand";
import { Button } from "./button";
import { cn } from "./cn";
import { useTheme } from "./theme";

export function ThemeToggle() {
  const { dark, toggle } = useTheme();
  return (
    <Button type="button" variant="ghost" size="icon-sm" onClick={toggle} aria-label={dark ? "Use the light theme" : "Use the dark theme"} title={dark ? "Light theme" : "Dark theme"}>
      {dark ? <Sun aria-hidden /> : <Moon aria-hidden />}
    </Button>
  );
}

/** The class of a main link, for a router's NavLink. */
export const navCls = ({ isActive }: { isActive: boolean }) =>
  cn("rounded-md px-2 py-1 text-sm font-medium text-ink2 hover:text-foreground", isActive && "bg-accent text-accent-foreground");

/** The class of the link around the brand. */
export const BRAND_LINK = "flex items-center gap-2.5 text-[17px] font-bold tracking-tight text-foreground no-underline";

export function Brand({ name, env }: { name: string; env: string }) {
  return (
    <>
      <Logo />
      <span>{name}</span>
      <span className="rounded-full border px-2 text-[11px] font-semibold tracking-wider text-ink2 uppercase">{env}</span>
    </>
  );
}

export function AppShell({ brand, nav, footer, children }: { brand: ReactNode; nav: ReactNode; footer: ReactNode; children: ReactNode }) {
  return (
    <div className="flex min-h-dvh flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-card focus:p-2">
        Skip to the content
      </a>
      <header className="sticky top-0 z-20 border-b border-grid bg-background/85 backdrop-blur">
        <div className="mx-auto flex min-h-16 max-w-6xl flex-wrap items-center justify-between gap-3 px-6 py-2">
          {brand}
          <nav aria-label="Main" className="flex flex-wrap items-center gap-2">
            {nav}
            <ThemeToggle />
          </nav>
        </div>
      </header>
      <main id="main" className="flex-1">
        {children}
      </main>
      <footer className="border-t border-grid py-6 text-sm text-muted-foreground">
        <div className="mx-auto max-w-6xl px-6">{footer}</div>
      </footer>
    </div>
  );
}
