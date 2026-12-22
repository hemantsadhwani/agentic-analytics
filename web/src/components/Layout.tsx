import { NavLink, Outlet, useLocation } from "react-router";
import { Moon, Sun } from "lucide-react";
import { useAuth } from "@/auth/AuthProvider";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { useTheme } from "@/hooks/theme";

/** Google's "G", standard colours, unchanged (developers.google.com/identity/branding-guidelines). */
export function GoogleG({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 48 48" aria-hidden="true" className={cn("size-4", className)}>
      <path fill="#EA4335" d="M24 9.5c3.54 0 6.71 1.22 9.21 3.6l6.85-6.85C35.9 2.38 30.47 0 24 0 14.62 0 6.51 5.38 2.56 13.22l7.98 6.19C12.43 13.72 17.74 9.5 24 9.5z" />
      <path fill="#4285F4" d="M46.98 24.55c0-1.57-.15-3.09-.38-4.55H24v9.02h12.94c-.58 2.96-2.26 5.48-4.78 7.18l7.73 6c4.51-4.18 7.09-10.36 7.09-17.65z" />
      <path fill="#FBBC05" d="M10.53 28.59c-.48-1.45-.76-2.99-.76-4.59s.27-3.14.76-4.59l-7.98-6.19C.92 16.46 0 20.12 0 24c0 3.88.92 7.54 2.56 10.78l7.97-6.19z" />
      <path fill="#34A853" d="M24 48c6.48 0 11.93-2.13 15.89-5.81l-7.73-6c-2.15 1.45-4.92 2.3-8.16 2.3-6.26 0-11.57-4.22-13.47-9.91l-7.98 6.19C6.51 42.62 14.62 48 24 48z" />
    </svg>
  );
}

export function Logo() {
  return (
    <svg viewBox="0 0 32 32" aria-hidden="true" className="size-7">
      <rect width="32" height="32" rx="9" className="fill-primary" />
      <path d="M9 17l4.5 4.5L23 11" fill="none" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" className="stroke-primary-foreground" />
    </svg>
  );
}

const initial = (name: string) => (name.match(/[A-Za-z0-9]/)?.[0] ?? "?").toUpperCase();

export function Avatar({ name, small }: { name: string; small?: boolean }) {
  return (
    <span aria-hidden className={cn("inline-grid place-items-center rounded-full bg-accent font-semibold text-accent-foreground", small ? "size-6 text-xs" : "size-7 text-sm")}>
      {initial(name)}
    </span>
  );
}

/** The test account stays for the four-eyes demo, reached at ?test-account; visitors see only Google. */
function SignInButtons({ hero }: { hero?: boolean }) {
  const a = useAuth();
  const { search } = useLocation();
  if (a.status !== "out") return null;
  const showTestAccount = !a.google || new URLSearchParams(search).has("test-account");
  return (
    <>
      {a.google ? (
        <Button type="button" variant="outline" size={hero ? "default" : "sm"} onClick={() => a.signIn("Google")}>
          <GoogleG />
          Continue with Google
        </Button>
      ) : null}
      {showTestAccount ? (
        <Button type="button" variant="link" size={hero ? "default" : "sm"} onClick={() => a.signIn()} title="Sign in with a test account">
          {hero ? "Sign in with a test account" : "Test account"}
        </Button>
      ) : null}
    </>
  );
}
export { SignInButtons };

function ThemeToggle() {
  const { dark, toggle } = useTheme();
  return (
    <Button type="button" variant="ghost" size="icon-sm" onClick={toggle} aria-label={dark ? "Use the light theme" : "Use the dark theme"} title={dark ? "Light theme" : "Dark theme"}>
      {dark ? <Sun aria-hidden /> : <Moon aria-hidden />}
    </Button>
  );
}

const navCls = ({ isActive }: { isActive: boolean }) =>
  cn("rounded-md px-2 py-1 text-sm font-medium text-ink2 hover:text-foreground", isActive && "bg-accent text-accent-foreground");

export function Layout() {
  const a = useAuth();
  return (
    <div className="flex min-h-dvh flex-col">
      <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-card focus:p-2">
        Skip to the content
      </a>
      <header className="sticky top-0 z-20 border-b border-grid bg-background/85 backdrop-blur">
        <div className="mx-auto flex min-h-16 max-w-6xl flex-wrap items-center justify-between gap-3 px-6 py-2">
          <NavLink to="/" className="flex items-center gap-2.5 text-[17px] font-bold tracking-tight text-foreground no-underline">
            <Logo />
            <span>Agentic Analytics</span>
            <span className="rounded-full border px-2 text-[11px] font-semibold tracking-wider text-ink2 uppercase">{a.env ?? "dev"}</span>
          </NavLink>
          <nav aria-label="Main" className="flex flex-wrap items-center gap-2">
            <span className="hidden items-center gap-4 pr-2 text-sm lg:flex">
              <a href="/#how" className="text-ink2 hover:text-foreground">How it works</a>
              <a href="/#features" className="text-ink2 hover:text-foreground">Features</a>
              <a href="/#stack" className="text-ink2 hover:text-foreground">Built with</a>
            </span>
            <NavLink to="/" end className={navCls}>
              Ask
            </NavLink>
            <NavLink to="/investigate" className={navCls}>
              Investigate
            </NavLink>
            <NavLink to="/ops" className={navCls}>
              Operations
            </NavLink>
            {a.status !== "off" ? (
              <>
                <NavLink to="/chat" className={navCls}>
                  My chat
                </NavLink>
                <NavLink to="/reports" className={navCls}>
                  Reports
                </NavLink>
              </>
            ) : null}
            {a.status === "in" ? (
              <span className="flex items-center gap-2 text-sm text-ink2" title={`Signed in as ${a.name}${a.approver ? " (approver)" : ""}`}>
                <Avatar name={a.name} />
                <span>{a.name}</span>
                {a.approver ? <span className="rounded-full bg-wash-good px-2 text-xs font-semibold text-good">Approver</span> : null}
              </span>
            ) : null}
            {a.note ? <span className="text-sm text-ink2" role="status">{a.note}</span> : null}
            <SignInButtons />
            {a.status === "in" ? (
              <Button type="button" variant="outline" size="sm" onClick={a.signOut}>
                Sign out
              </Button>
            ) : null}
            <ThemeToggle />
          </nav>
        </div>
      </header>
      <main id="main" className="flex-1">
        <Outlet />
      </main>
      <footer className="border-t border-grid py-6 text-sm text-muted-foreground">
        <div className="mx-auto max-w-6xl px-6">
          <p>
            {a.env === "prod" ? "Production" : "Development"} environment on AWS (Mumbai), with public sample data: Microsoft AdventureWorks DW (MIT licence).
            Models on Amazon Bedrock: Gemma 3 12B, DeepSeek V3.2 and Titan Text Embeddings V2 (Mumbai), Nova Lite (Asia Pacific), and our
            fine-tuned Nova Micro (United States, us-east-1).{" "}
            <a href="/privacy.html" className="text-primary underline">
              Privacy
            </a>
          </p>
        </div>
      </footer>
    </div>
  );
}
