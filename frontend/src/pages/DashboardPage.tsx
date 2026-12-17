import { useQuery } from "@tanstack/react-query";
import { Link, useLocation } from "react-router";
import { api } from "../api/client";
import { ASSET_TYPE_LABEL, type AssetType, type Summary } from "../api/inventory";
import BarChart from "../components/BarChart";
import { useAuth } from "../auth/AuthContext";
import type { HomelabWarning } from "../api/docs";
import { Alert, Badge, Card } from "../components/ui";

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

export default function DashboardPage() {
  const { me } = useAuth();
  const location = useLocation();
  const notice = (location.state as { notice?: string } | null)?.notice;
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
          <BarChart data={types.sort((a, b) => b[1] - a[1]).map(([t, n]) => [ASSET_TYPE_LABEL[t], n])} label="Assets nach Typ" />
        </Card>
      )}
      {summary.data && Object.keys(summary.data.os_counts ?? {}).length > 0 && (
        <Card title="Betriebssysteme">
          <BarChart
            data={Object.entries(summary.data.os_counts ?? {})}
            label="Assets je Betriebssystem"
            caption="Erkennung über SSH (os-release), Proxmox-Konfiguration und Gerätetyp"
          />
        </Card>
      )}
    </>
  );
}
