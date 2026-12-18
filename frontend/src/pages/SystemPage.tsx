/** Verwaltung › System: Zustand von API, Datenbank, Worker und Job-Engine. */
import { useQuery } from "@tanstack/react-query";
import { api, errorMessage } from "../api/client";
import { fetchHealth } from "../api/health";
import type { Summary, SystemStatus } from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Link } from "react-router";
import { useStartJob } from "../components/hooks";
import { Alert, Badge, Button, Card, DetailRow, formatDateTime } from "../components/ui";
import UpdateCard from "./UpdateCard";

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

function formatInterval(seconds: number) {
  if (seconds % 86400 === 0) return `alle ${seconds / 86400} Tag(e)`;
  if (seconds % 3600 === 0) return `alle ${seconds / 3600} h`;
  return `alle ${Math.round(seconds / 60)} min`;
}

function SystemCard() {
  const status = useQuery({
    queryKey: ["system", "status"],
    queryFn: () => api.get<SystemStatus>("/system/status"),
    refetchInterval: 15_000,
  });
  if (status.error) return <Alert>{errorMessage(status.error)}</Alert>;
  if (!status.data) return null;
  const s = status.data;
  return (
    <Card title="Job-Engine">
      {s.workers.length === 0 && (
        <div className="mb-3">
          <Alert>Kein Worker aktiv – Jobs werden nicht ausgeführt. Prüfe den Dienst nexora-worker (systemctl status nexora-worker).</Alert>
        </div>
      )}
      <dl className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
        <div className="flex justify-between py-2"><dt>Worker</dt><dd>{s.workers.map((w) => w.hostname).join(", ") || "–"}</dd></div>
        <div className="flex justify-between py-2"><dt>Wartend / laufend</dt><dd>{s.queued_jobs} / {s.running_jobs}</dd></div>
        <div className="flex justify-between py-2">
          <dt>Ältester wartender Job</dt>
          <dd>{s.oldest_queued_seconds === null ? "–" : `${Math.round(s.oldest_queued_seconds)} s`}</dd>
        </div>
        <div className="flex justify-between py-2"><dt>Fehler (24 h)</dt><dd>{s.failed_jobs_24h > 0 ? <Badge tone="bad">{s.failed_jobs_24h}</Badge> : "0"}</dd></div>
      </dl>
      <h3 className="mt-4 mb-1 text-sm font-medium">Zeitpläne</h3>
      <ul className="text-sm">
        {s.schedules.map((sch) => (
          <li key={sch.name} className="flex flex-wrap justify-between gap-2 py-1">
            <span>{sch.label} <span className="text-slate-600 dark:text-slate-400">({formatInterval(sch.interval_seconds)})</span></span>
            <span className="text-slate-600 dark:text-slate-400">zuletzt {formatDateTime(sch.last_enqueued_at)}</span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** Wartungsaufgaben, die früher unter „Jobs“ gestartet wurden. */
function MaintenanceCard() {
  const job = useStartJob();
  return (
    <Card title="Wartung">
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
        Beides läuft auch automatisch nach Zeitplan; hier kannst du es sofort anstoßen.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" onClick={() => job.start("maintenance.purge_sessions", "Abgelaufene Sitzungen werden entfernt.")}>
          Abgelaufene Sitzungen entfernen
        </Button>
        <Button variant="secondary" onClick={() => job.start("maintenance.purge_jobs", "Alte Jobs werden entfernt.")}>
          Alte Jobs entfernen
        </Button>
      </div>
      {job.message && <div className="mt-3"><Alert kind={job.message.kind}>{job.message.text} <Link to="/jobs" className="underline">Zum Protokoll</Link></Alert></div>}
    </Card>
  );
}

export default function SystemPage() {
  const { me } = useAuth();
  const health = useQuery({ queryKey: ["health"], queryFn: ({ signal }) => fetchHealth(signal) });
  const summary = useQuery({ queryKey: ["system", "summary"], queryFn: () => api.get<Summary>("/system/summary") });
  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">System</h1>
      <Card
        title="Systemstatus"
        actions={
          <Button variant="ghost" onClick={() => health.refetch()} disabled={health.isFetching}>
            Aktualisieren
          </Button>
        }
      >
        <div aria-live="polite">
          {health.isPending && <p className="py-3 text-sm text-slate-600 dark:text-slate-400">Wird geprüft …</p>}
          {health.data?.kind === "error" && <Alert>{health.data.message}</Alert>}
          {health.data?.kind === "ok" && (
            <dl className="divide-y divide-slate-200 dark:divide-slate-800">
              <StatusRow label="API" ok={health.data.data.status === "ok"} text={health.data.data.status === "ok" ? "Betriebsbereit" : "Eingeschränkt"} />
              <StatusRow label="Datenbank" ok={health.data.data.database === "ok"} text={health.data.data.database === "ok" ? "Verbunden" : "Nicht erreichbar"} />
              {summary.data && (
                <StatusRow label="Job-Worker" ok={summary.data.workers_online > 0} text={summary.data.workers_online > 0 ? "Aktiv" : "Nicht aktiv"} />
              )}
            </dl>
          )}
        </div>
      </Card>
      <Card title="Programm">
        <dl className="divide-y divide-slate-200 dark:divide-slate-800">
          <DetailRow label="Version">{__APP_VERSION__}</DetailRow>
        </dl>
      </Card>
      {me?.role === "admin" ? (
        <>
          <UpdateCard />
          <SystemCard />
          <MaintenanceCard />
        </>
      ) : (
        <Alert kind="info">Details zur Job-Engine sehen nur Administratoren.</Alert>
      )}
    </>
  );
}
