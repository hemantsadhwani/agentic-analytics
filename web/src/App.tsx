import { lazy } from "react";
import { Navigate, Route, Routes, useSearchParams } from "react-router";
import { AuthProvider } from "@/auth/AuthProvider";
import { useConfig } from "@/config";
import { Layout } from "@/components/Layout";
import { Loading } from "@/components/Loading";
import { ControlRoom } from "@/screens/ControlRoom";

// Other screens load on demand (Layout shows "Loading…" meanwhile): the first load is the control room.
const Cases = lazy(() => import("@/screens/Cases").then((m) => ({ default: m.Cases })));
const CasePage = lazy(() => import("@/screens/CasePage").then((m) => ({ default: m.CasePage })));
const Approvals = lazy(() => import("@/screens/Approvals").then((m) => ({ default: m.Approvals })));
const Agents = lazy(() => import("@/screens/Agents").then((m) => ({ default: m.Agents })));
const Quality = lazy(() => import("@/screens/Quality").then((m) => ({ default: m.Quality })));
const Ask = lazy(() => import("@/screens/Ask").then((m) => ({ default: m.Ask })));
const Investigate = lazy(() => import("@/screens/Investigate").then((m) => ({ default: m.Investigate })));
const Chat = lazy(() => import("@/screens/Chat").then((m) => ({ default: m.Chat })));
const Ops = lazy(() => import("@/screens/Ops").then((m) => ({ default: m.Ops })));
const Reports = lazy(() => import("@/screens/Reports").then((m) => ({ default: m.Reports })));
const LongInvestigations = lazy(() => import("@/screens/LongInvestigations").then((m) => ({ default: m.LongInvestigations })));

/** Long investigations when config.json says they are on; else Ask, as for any unknown path. */
function LongOrAsk() {
  const config = useConfig();
  if (config.isPending) return <Loading />;
  return config.data?.longInvestigations ? <LongInvestigations /> : <Ask />;
}

/** The control room. An old link to the first screen with a question (/?q=...) goes to Ask, which has moved. */
function Home() {
  const [params] = useSearchParams();
  return params.has("q") ? <Navigate to={`/ask?${params}`} replace /> : <ControlRoom />;
}

/** The seven menu screens, then the older ones; any other path is Ask (the site's 404 is the app). */
export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Home />} />
        <Route path="cases" element={<Cases />} />
        <Route path="cases/:id" element={<CasePage />} />
        <Route path="approvals" element={<Approvals />} />
        <Route path="agents" element={<Agents />} />
        <Route path="ops" element={<Ops />} />
        <Route path="quality" element={<Quality />} />
        <Route path="ask" element={<Ask />} />
        <Route path="investigate" element={<Investigate />} />
        <Route path="chat" element={<Chat />} />
        <Route path="reports" element={<Reports />} />
        <Route path="reports/:id" element={<Reports />} />
        <Route path="long/:id?" element={<LongOrAsk />} />
        <Route path="*" element={<Ask />} />
      </Route>
    </Routes>
  );
}

export function App() {
  return (
    <AuthProvider>
      <AppRoutes />
    </AuthProvider>
  );
}
