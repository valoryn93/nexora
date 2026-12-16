import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router";
import { api, errorMessage } from "../api/client";
import { fetchHealth } from "../api/health";
import { ASSET_TYPE_LABEL, type AssetType, type Summary, type SystemStatus } from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import type { HomelabWarning } from "../api/docs";
import { Alert, Badge, Button, Card, formatDateTime } from "../components/ui";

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

function Tile({ label, value, to }: { label: string; value: number | string; to?: string }) {
  const body = (
    <>
      <p className="text-2xl font-semibold tabular-nums">{value}</p>
      <p className="text-sm text-slate-600 dark:text-slate-400">{label}</p>
    </>
  );
  const cls = "rounded-xl border border-slate-200 p-4 dark:border-slate-800";
  return to ? <Link to={to} className={`${cls} hover:bg-slate-50 dark:hover:bg-slate-900`}>{body}</Link> : <div className={cls}>{body}</div>;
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
          <Alert>Kein Worker aktiv – Jobs werden nicht ausgeführt. Bitte Dienst nexora-worker prüfen.</Alert>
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

export default function DashboardPage() {
  const { me } = useAuth();
  const location = useLocation();
  const notice = (location.state as { notice?: string } | null)?.notice;
  const health = useQuery({ queryKey: ["health"], queryFn: ({ signal }) => fetchHealth(signal) });
  const summary = useQuery({ queryKey: ["system", "summary"], queryFn: () => api.get<Summary>("/system/summary") });
  const warnings = useQuery({ queryKey: ["warnings"], queryFn: () => api.get<HomelabWarning[]>("/warnings") });
  const types = Object.entries(summary.data?.assets_by_type ?? {}) as [AssetType, number][];
  const total = types.reduce((sum, [, n]) => sum + n, 0);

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
      {summary.data && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Tile label="Assets" value={total} to="/assets" />
          <Tile label="Netze" value={summary.data.networks} to="/netze" />
          <Tile label="Worker online" value={summary.data.workers_online} to="/jobs" />
          <Tile label="Fehlgeschlagene Jobs (24 h)" value={summary.data.failed_jobs_24h} to="/jobs" />
        </div>
      )}
      {summary.data && summary.data.pending_candidates > 0 && (
        <Alert kind="info">
          <Link to="/discovery/freigabe" className="underline">
            {summary.data.pending_candidates} neue(r) Fund(e) der Discovery warten auf Freigabe.
          </Link>
        </Alert>
      )}
      {summary.data && summary.data.failed_sources > 0 && (
        <Alert>
          <Link to="/discovery" className="underline">
            {summary.data.failed_sources} Discovery-Quelle(n) mit Fehler bei der letzten Abfrage.
          </Link>
        </Alert>
      )}
      {summary.data && summary.data.unknown_clients > 0 && (
        <Alert kind="info">
          <Link to="/clients" className="underline">
            {summary.data.unknown_clients} unbekannte(s) Gerät(e) im Netz (DHCP/ARP).
          </Link>
        </Alert>
      )}
      {summary.data && summary.data.missing_assets > 0 && (
        <Alert kind="info">
          <Link to="/assets?status=missing" className="underline">
            {summary.data.missing_assets} Asset(s) wurden von der Discovery nicht mehr gefunden.
          </Link>
        </Alert>
      )}
      {warnings.data && warnings.data.length > 0 && (
        <Card title={`Hinweise (${warnings.data.length})`}>
          <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
            {warnings.data.map((w, i) => (
              <li key={`${w.code}-${w.asset_id ?? i}`} className="flex flex-wrap items-start gap-2 py-1.5">
                <Badge tone={w.severity === "critical" ? "bad" : "warn"}>{w.severity === "critical" ? "Kritisch" : "Warnung"}</Badge>
                <span className="min-w-0 flex-1">
                  {w.asset_id && <Link to={`/assets/${w.asset_id}`} className="font-medium underline">{w.asset_name}</Link>}
                  {w.asset_id && ": "}
                  {w.message}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {types.length > 0 && (
        <Card title="Assets nach Typ">
          <ul className="grid grid-cols-1 gap-1 text-sm sm:grid-cols-2">
            {types.sort((a, b) => b[1] - a[1]).map(([type, count]) => (
              <li key={type} className="flex justify-between">
                <span>{ASSET_TYPE_LABEL[type]}</span>
                <span className="tabular-nums">{count}</span>
              </li>
            ))}
          </ul>
        </Card>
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
      {me?.role === "admin" && <SystemCard />}
    </>
  );
}
