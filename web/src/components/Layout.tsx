import { Suspense, useLayoutEffect } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigationType } from "react-router";
import { useConfig } from "@/config";
import { useAuth } from "@/auth/AuthProvider";
import { Loading } from "@/components/Loading";
import { Button } from "@agentic/console-kit/button";
import { Avatar, GoogleG } from "@agentic/console-kit/brand";
import { AppShell, Brand, BRAND_LINK, HeaderName, navCls } from "@agentic/console-kit/shell";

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

/** The menu, in the order of the work: what happens, what waits, who does it, how well, and the question box. */
const MENU = [
  ["/", "Control room"],
  ["/cases", "Cases"],
  ["/approvals", "Approvals"],
  ["/agents", "Agents"],
  ["/ops", "Operations"],
  ["/quality", "Quality"],
  ["/ask", "Ask"],
] as const;

/** The screens that are not in the menu, linked at the foot of every page. */
function MoreScreens() {
  const signInExists = useAuth().status !== "off";
  const long = useConfig().data?.longInvestigations === true;
  const screens: [string, string][] = [["/investigate", "Investigate"]];
  if (signInExists) screens.push(["/chat", "My chat"], ["/reports", "Reports"]);
  if (signInExists && long) screens.push(["/long", "Long investigations"]);
  return (
    <nav aria-label="More" className="mb-3 flex flex-wrap gap-4">
      {screens.map(([to, name]) => (
        <Link key={to} to={to} className="text-primary underline">
          {name}
        </Link>
      ))}
    </nav>
  );
}

/** A new screen starts at its top. Going back keeps the browser's own place. */
function useStartAtTop() {
  const { pathname } = useLocation();
  const way = useNavigationType();
  useLayoutEffect(() => {
    if (way !== "POP") window.scrollTo({ top: 0, behavior: "instant" });
  }, [pathname, way]);
}

export function Layout() {
  useStartAtTop();
  const a = useAuth();
  const menu = MENU.map(([to, name]) => (
    <NavLink key={to} to={to} end={to === "/"} className={navCls}>
      {name}
    </NavLink>
  ));
  const account = (
    <>
      {a.status === "in" ? (
        <span className="contents text-sm text-ink2" title={`Signed in as ${a.name}${a.approver ? " (approver)" : ""}`}>
          <Avatar name={a.name} />
          <HeaderName name={a.name} />
          {a.approver ? <span className="shrink-0 rounded-full bg-wash-good px-2 text-xs font-semibold text-good">Approver</span> : null}
        </span>
      ) : null}
      <SignInButtons />
      {a.status === "in" ? (
        <Button type="button" variant="outline" size="sm" onClick={a.signOut}>
          Sign out
        </Button>
      ) : null}
    </>
  );
  const footer = (
    <>
      <MoreScreens />
      <p>
        {a.env === "prod" ? "Production" : "Development"} environment on AWS (Mumbai), with public sample data: Microsoft AdventureWorks DW (MIT licence).
        Models on Amazon Bedrock: Gemma 3 12B, DeepSeek V3.2 and Titan Text Embeddings V2 (Mumbai), Nova Lite (Asia Pacific), and our
        fine-tuned Nova Micro (United States, us-east-1).{" "}
        <a href="/privacy.html" className="text-primary underline">
          Privacy
        </a>
      </p>
    </>
  );
  const brand = (
    <NavLink to="/" className={BRAND_LINK}>
      <Brand name="Sales Control Tower" env={a.env ?? "dev"} />
    </NavLink>
  );
  return (
    <AppShell brand={brand} menu={menu} account={account} footer={footer}>
      {a.note ? <p role="status" className="mx-auto max-w-6xl px-6 pt-3 text-ink2">{a.note}</p> : null}
      <Suspense fallback={<Loading />}>
        <Outlet />
      </Suspense>
    </AppShell>
  );
}
