import { MutationCache, QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Suspense, lazy, useState, type ReactNode } from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router";
import { ApiError } from "./api/client";
import { AuthProvider, ME_KEY, useAuth } from "./auth/AuthContext";
import Layout from "./components/Layout";
import AccountPage from "./pages/AccountPage";
import AssetDetailPage from "./pages/AssetDetailPage";
import AssetFormPage from "./pages/AssetFormPage";
import AssetsPage from "./pages/AssetsPage";
import { JobDetailPage, JobsPage } from "./pages/JobsPage";
import { NetworkDetailPage, NetworksPage } from "./pages/NetworksPage";
import AuditPage from "./pages/AuditPage";
import ChangePasswordPage from "./pages/ChangePasswordPage";
import DashboardPage from "./pages/DashboardPage";
import { CandidatesPage, SourceFormPage, SourcesPage } from "./pages/DiscoveryPage";
import LoginPage from "./pages/LoginPage";
import ClientsPage from "./pages/ClientsPage";
import SnmpPage from "./pages/SnmpPage";
import { AccessPage, ServicesPage } from "./pages/AssetDocs";
import {
  DocumentationPage,
  RecordFormPage,
  RecordPage,
  SitesPage,
  TemplatesPage,
} from "./pages/KnowledgePages";
import ReportsPage from "./pages/ReportsPage";
import ScanPage from "./pages/ScanPage";
import SystemPage from "./pages/SystemPage";
import SshPage from "./pages/SshPage";
import UsersPage from "./pages/UsersPage";

// Die Topologie bringt Cytoscape mit; sie wird erst beim Aufruf geladen.
const TopologyPage = lazy(() => import("./pages/TopologyPage"));

export function createQueryClient(): QueryClient {
  // Abgelaufene Sitzung: Benutzer zurücksetzen, die Routen leiten zur Anmeldung um.
  const onError = (err: unknown) => {
    if (err instanceof ApiError && err.status === 401) client.setQueryData(ME_KEY, null);
  };
  const client: QueryClient = new QueryClient({
    queryCache: new QueryCache({ onError }),
    mutationCache: new MutationCache({ onError }),
    defaultOptions: {
      queries: {
        // Keine Wiederholung bei Client-Fehlern (401, 403, 404 …).
        retry: (count, err) => !(err instanceof ApiError && err.status < 500) && count < 2,
        refetchOnWindowFocus: false,
      },
    },
  });
  return client;
}

function Loading() {
  return <p className="p-6 text-sm text-slate-600">Wird geladen …</p>;
}

function RequireAuth({ children, allowPasswordChange = false }: { children: ReactNode; allowPasswordChange?: boolean }) {
  const { me, loading } = useAuth();
  const location = useLocation();
  if (loading) return <Loading />;
  if (!me) return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  if (me.must_change_password && !allowPasswordChange) {
    return <Navigate to="/passwort-aendern" replace />;
  }
  return <>{children}</>;
}

function RequireAdmin({ children }: { children: ReactNode }) {
  const { me } = useAuth();
  if (me?.role !== "admin") return <Navigate to="/" replace />;
  return <>{children}</>;
}

function NotFound() {
  return <p className="text-sm">Diese Seite gibt es nicht.</p>;
}

export function AppRoutes() {
  return (
    <Routes>
      <Route path="/login" element={<LoginPage />} />
      <Route
        path="/passwort-aendern"
        element={
          <RequireAuth allowPasswordChange>
            <ChangePasswordPage />
          </RequireAuth>
        }
      />
      <Route
        element={
          <RequireAuth>
            <Layout />
          </RequireAuth>
        }
      >
        <Route index element={<DashboardPage />} />
        <Route path="konto" element={<AccountPage />} />
        <Route path="assets" element={<AssetsPage />} />
        <Route path="assets/neu" element={<RequireAdmin><AssetFormPage /></RequireAdmin>} />
        <Route path="assets/:id" element={<AssetDetailPage />} />
        <Route path="assets/:id/bearbeiten" element={<RequireAdmin><AssetFormPage /></RequireAdmin>} />
        <Route path="netze" element={<NetworksPage />} />
        <Route path="netze/:id" element={<NetworkDetailPage />} />
        <Route path="discovery" element={<SourcesPage />} />
        <Route path="discovery/freigabe" element={<CandidatesPage />} />
        <Route path="discovery/neu" element={<RequireAdmin><SourceFormPage /></RequireAdmin>} />
        <Route path="discovery/:id/bearbeiten" element={<RequireAdmin><SourceFormPage /></RequireAdmin>} />
        <Route path="ssh" element={<SshPage />} />
        <Route path="snmp" element={<SnmpPage />} />
        <Route path="clients" element={<ClientsPage />} />
        <Route path="scan" element={<ScanPage />} />
        <Route
          path="topologie"
          element={
            <Suspense fallback={<p className="text-sm">Wird geladen …</p>}>
              <TopologyPage />
            </Suspense>
          }
        />
        <Route path="dienste" element={<ServicesPage />} />
        <Route path="berichte" element={<ReportsPage />} />
        <Route path="system" element={<SystemPage />} />
        <Route path="zugaenge" element={<AccessPage />} />
        <Route path="standorte" element={<SitesPage />} />
        <Route path="doku" element={<DocumentationPage />} />
        <Route path="doku/neu" element={<RequireAdmin><RecordFormPage /></RequireAdmin>} />
        <Route path="doku/:id" element={<RecordPage />} />
        <Route path="doku/:id/bearbeiten" element={<RequireAdmin><RecordFormPage /></RequireAdmin>} />
        <Route path="vorlagen" element={<RequireAdmin><TemplatesPage /></RequireAdmin>} />
        <Route path="jobs" element={<JobsPage />} />
        <Route path="jobs/:id" element={<JobDetailPage />} />
        <Route
          path="benutzer"
          element={
            <RequireAdmin>
              <UsersPage />
            </RequireAdmin>
          }
        />
        <Route
          path="audit"
          element={
            <RequireAdmin>
              <AuditPage />
            </RequireAdmin>
          }
        />
        <Route path="*" element={<NotFound />} />
      </Route>
    </Routes>
  );
}

export default function App({ client }: { client?: QueryClient }) {
  const [queryClient] = useState(() => client ?? createQueryClient());
  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <BrowserRouter>
          <AppRoutes />
        </BrowserRouter>
      </AuthProvider>
    </QueryClientProvider>
  );
}
