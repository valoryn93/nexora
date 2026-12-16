import { useQuery } from "@tanstack/react-query";
import { useLocation } from "react-router";
import { fetchHealth } from "../api/health";
import { useAuth } from "../auth/AuthContext";
import { Alert, Button, Card } from "../components/ui";

function StatusRow({ label, ok, text }: { label: string; ok: boolean; text: string }) {
  return (
    <div className="flex items-center justify-between py-3">
      <dt className="text-sm text-slate-600 dark:text-slate-400">{label}</dt>
      <dd className="flex items-center gap-2 font-medium">
        <span
          aria-hidden="true"
          className={`inline-block h-2.5 w-2.5 rounded-full ${ok ? "bg-emerald-500" : "bg-red-500"}`}
        />
        {text}
      </dd>
    </div>
  );
}

export default function DashboardPage() {
  const { me } = useAuth();
  const location = useLocation();
  const notice = (location.state as { notice?: string } | null)?.notice;
  const health = useQuery({ queryKey: ["health"], queryFn: ({ signal }) => fetchHealth(signal) });

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Übersicht</h1>
      {notice && <Alert kind="info">{notice}</Alert>}
      {me && me.role === "admin" && !me.totp_enabled && (
        <Alert kind="info">
          Für Ihr Administratorkonto ist keine Zwei-Faktor-Anmeldung eingerichtet. Empfohlen unter
          „Mein Konto“.
        </Alert>
      )}
      <Card
        title="Systemstatus"
        actions={
          <Button variant="ghost" onClick={() => health.refetch()} disabled={health.isFetching}>
            Aktualisieren
          </Button>
        }
      >
        <div aria-live="polite">
          {health.isPending && (
            <p className="py-3 text-sm text-slate-600 dark:text-slate-400">Wird geprüft …</p>
          )}
          {health.data?.kind === "error" && <Alert>{health.data.message}</Alert>}
          {health.data?.kind === "ok" && (
            <dl className="divide-y divide-slate-200 dark:divide-slate-800">
              <StatusRow
                label="API"
                ok={health.data.data.status === "ok"}
                text={health.data.data.status === "ok" ? "Betriebsbereit" : "Eingeschränkt"}
              />
              <StatusRow
                label="Datenbank"
                ok={health.data.data.database === "ok"}
                text={health.data.data.database === "ok" ? "Verbunden" : "Nicht erreichbar"}
              />
            </dl>
          )}
        </div>
      </Card>
    </>
  );
}
