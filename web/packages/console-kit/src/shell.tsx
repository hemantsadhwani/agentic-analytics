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
  cn("rounded-md px-2 py-1 text-sm font-medium whitespace-nowrap lg:px-1.5 text-ink2 hover:text-foreground", isActive && "bg-accent text-accent-foreground");

/** A name in the header. It gives up its room before the menu does: when it does not fit whole, it drops to a
 *  second line that is cut away, so nobody sees half a name. */
export function HeaderName({ name }: { name: string }) {
  return (
    <span className="flex h-6 min-w-0 shrink-[9999] flex-wrap content-start overflow-hidden leading-6">
      <span className="h-6 w-px" />
      <span className="max-w-16 truncate">{name}</span>
    </span>
  );
}

/** The class of the link around the brand. */
export const BRAND_LINK = "flex shrink-0 items-center gap-2.5 text-[17px] font-bold tracking-tight whitespace-nowrap text-foreground no-underline";

export function Brand({ name, env }: { name: string; env: string }) {
  return (
    <>
      <Logo />
      <span>{name}</span>
      <span className="rounded-full border px-2 text-[11px] font-semibold tracking-wider text-ink2 uppercase">{env}</span>
    </>
  );
}

type ShellProps = { brand: ReactNode; /** the main links */ menu: ReactNode; /** who is signed in, and the buttons */ account: ReactNode; footer: ReactNode; children: ReactNode };

/** From a laptop's width on, the header is one line with any font: the name in `account` goes first (`HeaderName`),
 *  and then the menu scrolls. On a narrower window the header may take more lines. */
export function AppShell({ brand, menu, account, footer, children }: ShellProps) {
  return (
    <div className="flex min-h-dvh flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-card focus:p-2">
        Skip to the content
      </a>
      <header className="sticky top-0 z-20 border-b border-grid bg-background">
        <div className="mx-auto flex min-h-16 max-w-6xl flex-wrap items-center justify-between gap-3 px-6 py-2 lg:flex-nowrap">
          {brand}
          <nav aria-label="Main" className="flex min-w-0 flex-wrap items-center gap-2 lg:flex-nowrap">
            <div className="flex flex-wrap items-center gap-x-1 gap-y-2 lg:min-w-0 lg:flex-nowrap lg:overflow-x-auto lg:py-1 lg:[scrollbar-width:none]">{menu}</div>
            {account}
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
