import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router";
import { AuthProvider } from "@/auth/AuthProvider";
import { useConfig } from "@/config";
import { Layout } from "@/components/Layout";
import { Ask } from "@/screens/Ask";

// Other screens load on demand: the first load is the public Ask page.
const Investigate = lazy(() => import("@/screens/Investigate").then((m) => ({ default: m.Investigate })));
const Chat = lazy(() => import("@/screens/Chat").then((m) => ({ default: m.Chat })));
const Ops = lazy(() => import("@/screens/Ops").then((m) => ({ default: m.Ops })));
const Reports = lazy(() => import("@/screens/Reports").then((m) => ({ default: m.Reports })));
const LongInvestigations = lazy(() => import("@/screens/LongInvestigations").then((m) => ({ default: m.LongInvestigations })));

const Loading = () => <p className="px-6 py-16 text-center text-muted-foreground">Loading…</p>;

/** Long investigations when config.json says they are on; else Ask, as for any unknown path. */
function LongOrAsk() {
  const config = useConfig();
  if (config.isPending) return <Loading />;
  return config.data?.longInvestigations ? <Suspense fallback={<Loading />}><LongInvestigations /></Suspense> : <Ask />;
}

/** Routes: /, /investigate, /ops, /chat, /reports, /reports/:id, /long/:id?; any other path is Ask (the site's 404 is the app). */
export function AppRoutes() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<Ask />} />
        <Route path="investigate" element={<Suspense fallback={<Loading />}><Investigate /></Suspense>} />
        <Route path="ops" element={<Suspense fallback={<Loading />}><Ops /></Suspense>} />
        <Route path="chat" element={<Suspense fallback={<Loading />}><Chat /></Suspense>} />
        <Route path="reports" element={<Suspense fallback={<Loading />}><Reports /></Suspense>} />
        <Route path="reports/:id" element={<Suspense fallback={<Loading />}><Reports /></Suspense>} />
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
