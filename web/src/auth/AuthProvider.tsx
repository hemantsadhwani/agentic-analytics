import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import type { UserManager } from "oidc-client-ts";
import { useQueryClient } from "@tanstack/react-query";
import { setSession } from "@/api/client";
import { useConfig, type AuthConfig } from "@/config";
import {
  displayName,
  finishSignIn,
  isApproverToken,
  isCallback,
  isLive,
  makeManager,
  signInRedirect,
  signOutRedirect,
} from "./oidc";

type Status = "loading" | "off" | "out" | "in";

export type Auth = {
  status: Status;
  env: string | null;
  google: boolean;
  name: string;
  approver: boolean;
  note: string;
  token: string | null;
  signIn: (provider?: "Google") => void;
  signOut: () => void;
  setServerName: (name: string) => void;
};

const Ctx = createContext<Auth | null>(null);

export function useAuth(): Auth {
  const a = useContext(Ctx);
  if (!a) throw new Error("useAuth outside AuthProvider");
  return a;
}

/** Tests and stories: a fixed auth value. */
export const AuthContext = Ctx;

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const { data: cfg, isPending } = useConfig();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const mgr = useRef<UserManager | null>(null);
  const authCfg = useRef<AuthConfig | null>(null);
  const [status, setStatus] = useState<Status>("loading");
  const [token, setToken] = useState<{ access: string; exp: number } | null>(null);
  const [note, setNote] = useState("");
  const [serverName, setServerName] = useState<string | null>(null);
  const tokenRef = useRef(token);
  useEffect(() => {
    tokenRef.current = token;
  }, [token]);

  /** Drops everything that was answered to the person. The screens ask again when `status` changes. */
  const forgetAnswers = useCallback(() => {
    for (const key of ["me", "reports", "tower"]) qc.removeQueries({ queryKey: [key] });
  }, [qc]);

  const signedOut = useCallback(
    (message?: string) => {
      void mgr.current?.removeUser();
      tokenRef.current = null;
      setToken(null);
      setServerName(null);
      setStatus("out");
      if (message) setNote(message);
      forgetAnswers();
    },
    [forgetAnswers],
  );

  useEffect(() => {
    setSession({
      token: () => {
        const t = tokenRef.current;
        return t && Date.now() < t.exp ? t.access : null;
      },
      expired: () => tokenRef.current !== null && Date.now() >= tokenRef.current.exp,
      onExpired: (m) => signedOut(m),
    });
  }, [signedOut]);

  useEffect(() => {
    if (isPending) return;
    const a = cfg?.auth ?? null;
    if (!a) return; // sign-in is off here: the public page only (status "off" below)
    authCfg.current = a;
    const m = makeManager(a);
    mgr.current = m;
    let live = true;
    (async () => {
      let returnTo: string | null = null;
      if (isCallback()) {
        const r = await finishSignIn(m);
        returnTo = r.user ? r.returnTo : null;
      }
      const u = await m.getUser();
      if (!live) return;
      if (isLive(u)) {
        const t = { access: u.access_token, exp: ((u.expires_at ?? 0) - 60) * 1000 };
        tokenRef.current = t; // before the first signed-in query runs
        setToken(t);
        setNote("");
        setStatus("in");
        if (returnTo) navigate(returnTo === "/ask" ? "/chat" : returnTo, { replace: true });
      } else {
        if (u) await m.removeUser();
        setStatus("out");
      }
    })().catch(() => live && setStatus("out")); // the stored sign-in cannot be read: a visitor, or the screens would wait for ever
    return () => {
      live = false;
    };
  }, [cfg, isPending, navigate]);

  const value = useMemo<Auth>(() => {
    const access = token?.access ?? null;
    return {
      status: !cfg?.auth && cfg !== undefined ? "off" : status,
      env: cfg?.env ?? null,
      google: cfg?.auth?.google === true,
      name: serverName ?? (access ? displayName(access) : ""),
      approver: access ? isApproverToken(access) : false,
      note,
      token: access,
      signIn: (provider) => {
        if (mgr.current) void signInRedirect(mgr.current, provider, window.location.pathname + window.location.search);
      },
      signOut: () => {
        tokenRef.current = null;
        setToken(null);
        setStatus("loading"); // the page is about to leave: nobody asks until it is back
        forgetAnswers();
        if (mgr.current && authCfg.current) void signOutRedirect(mgr.current, authCfg.current);
      },
      setServerName: (n) => setServerName(n),
    };
  }, [status, cfg, token, note, serverName, forgetAnswers]);

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}
