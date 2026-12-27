import { NavLink, Outlet, useLocation } from "react-router";
import { useConfig } from "@/config";
import { useAuth } from "@/auth/AuthProvider";
import { Button } from "@agentic/console-kit/button";
import { Avatar, GoogleG } from "@agentic/console-kit/brand";
import { AppShell, Brand, BRAND_LINK, navCls } from "@agentic/console-kit/shell";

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

export function Layout() {
  const a = useAuth();
  const long = useConfig().data?.longInvestigations === true;
  const nav = (
    <>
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
          {long ? (
            <NavLink to="/long" className={navCls}>
              Long investigations
            </NavLink>
          ) : null}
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
    </>
  );
  const footer = (
    <p>
      {a.env === "prod" ? "Production" : "Development"} environment on AWS (Mumbai), with public sample data: Microsoft AdventureWorks DW (MIT licence).
      Models on Amazon Bedrock: Gemma 3 12B, DeepSeek V3.2 and Titan Text Embeddings V2 (Mumbai), Nova Lite (Asia Pacific), and our
      fine-tuned Nova Micro (United States, us-east-1).{" "}
      <a href="/privacy.html" className="text-primary underline">
        Privacy
      </a>
    </p>
  );
  const brand = (
    <NavLink to="/" className={BRAND_LINK}>
      <Brand name="Agentic Analytics" env={a.env ?? "dev"} />
    </NavLink>
  );
  return (
    <AppShell brand={brand} nav={nav} footer={footer}>
      <Outlet />
    </AppShell>
  );
}
