import { Loader2 } from "lucide-react";
import { lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router";
import AppShell from "@/components/AppShell";
import { useAuth } from "@/lib/auth";
import { LoginPage, RegisterPage } from "@/pages/Auth";
import Landing from "@/pages/Landing";
import NotFound from "@/pages/NotFound";

const Overview = lazy(() => import("@/pages/Overview"));
const Explorer = lazy(() => import("@/pages/Explorer"));
const Services = lazy(() => import("@/pages/Services"));
const Budgets = lazy(() => import("@/pages/Budgets"));
const Anomalies = lazy(() => import("@/pages/Anomalies"));
const Forecast = lazy(() => import("@/pages/Forecast"));
const AIAnalysis = lazy(() => import("@/pages/AIAnalysis"));
const Reports = lazy(() => import("@/pages/Reports"));
const Accounts = lazy(() => import("@/pages/Accounts"));
const Imports = lazy(() => import("@/pages/Imports"));
const Settings = lazy(() => import("@/pages/Settings"));

function FullPageSpinner() {
  return (
    <div className="flex min-h-[50vh] items-center justify-center" role="status" aria-label="Loading">
      <Loader2 className="size-6 animate-spin text-muted-foreground" />
    </div>
  );
}

function RequireAuth({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  const location = useLocation();
  if (status === "loading") return <FullPageSpinner />;
  if (status === "anonymous") return <Navigate to={`/login?next=${encodeURIComponent(location.pathname + location.search)}`} replace />;
  return <>{children}</>;
}

function GuestOnly({ children }: { children: ReactNode }) {
  const { status } = useAuth();
  if (status === "loading") return <FullPageSpinner />;
  if (status === "authenticated") return <Navigate to="/app" replace />;
  return <>{children}</>;
}

export default function App() {
  return (
    <Suspense fallback={<FullPageSpinner />}>
      <Routes>
        <Route path="/" element={<Landing />} />
        <Route path="/login" element={<GuestOnly><LoginPage /></GuestOnly>} />
        <Route path="/register" element={<GuestOnly><RegisterPage /></GuestOnly>} />
        <Route
          path="/app"
          element={
            <RequireAuth>
              <AppShell />
            </RequireAuth>
          }
        >
          <Route index element={<Overview />} />
          <Route path="explorer" element={<Explorer />} />
          <Route path="costs" element={<Navigate to="/app/explorer" replace />} />
          <Route path="services" element={<Services />} />
          <Route path="budgets" element={<Budgets />} />
          <Route path="alerts" element={<Navigate to="/app/budgets?tab=alerts" replace />} />
          <Route path="anomalies" element={<Anomalies />} />
          <Route path="forecast" element={<Forecast />} />
          <Route path="ai" element={<AIAnalysis />} />
          <Route path="reports" element={<Reports />} />
          <Route path="accounts" element={<Accounts />} />
          <Route path="imports" element={<Imports />} />
          <Route path="settings" element={<Settings />} />
          <Route path="*" element={<NotFound inApp />} />
        </Route>
        <Route path="*" element={<NotFound />} />
      </Routes>
    </Suspense>
  );
}
