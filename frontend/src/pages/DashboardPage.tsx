import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useLocation } from "react-router";
import { api, errorMessage } from "../api/client";
import { ASSET_TYPE_LABEL, JOB_STATUS_LABEL, type AssetType, type Job, type Summary } from "../api/inventory";
import PieChart, { STATUS_TONE, type Slice } from "../components/PieChart";
import { HEALTH_LABEL, type Health } from "../components/StatusDot";
import { useState } from "react";
import { useAuth } from "../auth/AuthContext";
import type { HomelabWarning } from "../api/docs";
import { PinnedCard } from "./KnowledgePages";
import { Alert, Badge, Button, Card, formatDateTime } from "../components/ui";
import { confirmDialog } from "../components/confirm";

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

/** Fehlgeschlagene und unterbrochene Jobs der letzten 24 Stunden; Meldungen lassen sich löschen. */
function FailedJobs({ admin }: { admin: boolean }) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const failures = useQuery({ queryKey: ["jobs", "recent-failures"], queryFn: () => api.get<Job[]>("/jobs/recent-failures") });
  const items = failures.data ?? [];
  if (items.length === 0 && !error) return null;
  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    await queryClient.invalidateQueries({ queryKey: ["system"] });
  };
  const run = async (action: () => Promise<unknown>) => {
    setError(null);
    try {
      await action();
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  return (
    <section aria-label="Fehlgeschlagene Jobs" className="rounded-xl border border-red-300 bg-red-50 p-4 text-sm text-red-900 dark:border-red-900 dark:bg-red-950/40 dark:text-red-100">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-medium">Fehlgeschlagene Jobs (letzte 24 Stunden)</h2>
        {admin && items.length > 1 && (
          <Button
            variant="secondary"
            size="sm"
            onClick={async () => {
              if (!(await confirmDialog({ title: "Alle Meldungen löschen?", message: `${items.length} fehlgeschlagene Jobs werden samt Protokoll gelöscht.`, confirmLabel: "Löschen", danger: true }))) return;
              await run(() => api.post("/jobs/recent-failures/clear"));
            }}
          >
            Alle löschen
          </Button>
        )}
      </div>
      {error && <p role="alert" className="mt-2">{error}</p>}
      <ul className="mt-2 flex flex-col gap-2">
        {items.map((j) => (
          <li key={j.id} className="flex flex-wrap items-center justify-between gap-2">
            <span>
              <Link to={`/jobs/${j.id}`} className="font-medium underline">{j.label}</Link>
              <span className="ml-2 text-xs">
                {JOB_STATUS_LABEL[j.status]} · {formatDateTime(j.finished_at)}
              </span>
            </span>
            {admin && (
              <Button
                variant="secondary"
                size="sm"
                aria-label={`Meldung zu ${j.label} löschen`}
                onClick={() => run(() => api.delete(`/jobs/${j.id}`))}
              >
                Löschen
              </Button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

const SETUP_HIDDEN = "nexora.setup-hidden";

function readHidden(): boolean {
  try {
    return window.localStorage.getItem(SETUP_HIDDEN) === "1";
  } catch {
    return false;
  }
}

/** Erste Schritte nach der Installation; verschwindet, sobald alles erledigt ist. */
function SetupChecklist({ summary, total }: { summary: Summary; total: number }) {
  const [hidden, setHidden] = useState(readHidden);
  const steps = [
    { done: (summary.sources ?? 0) > 0, title: "Discovery-Quelle anlegen", text: "Proxmox VE, PBS, OPNsense oder Home Assistant mit einem nur lesenden Token verbinden.", to: "/discovery/neu", action: "Quelle anlegen" },
    { done: total > 0, title: "Funde freigeben", text: "Die erste Abfrage füllt die Freigabeliste. Eindeutige Funde übernimmst du mit einem Klick.", to: "/discovery/freigabe", action: "Zur Freigabe" },
    { done: (summary.reports ?? 0) > 0, title: "Ersten Bericht erzeugen", text: "Der Gesamtbericht fasst das Homelab als PDF zusammen.", to: "/berichte", action: "Zu den Berichten" },
  ];
  if (hidden || steps.every((s) => s.done)) return null;
  const next = steps.findIndex((s) => !s.done);
  return (
    <Card
      title="Erste Schritte"
      actions={
        <Button variant="ghost" size="sm" onClick={() => {
          try { window.localStorage.setItem(SETUP_HIDDEN, "1"); } catch { /* nur Komfort */ }
          setHidden(true);
        }}>Ausblenden</Button>
      }
    >
      <ol className="grid gap-3 sm:grid-cols-3">
        {steps.map((step, i) => (
          <li key={step.title} className={`rounded-lg border p-3 ${i === next ? "border-sky-400 bg-sky-50 dark:border-sky-700 dark:bg-sky-950" : "border-slate-200 dark:border-slate-800"}`}>
            <p className="flex items-center gap-2 text-sm font-medium">
              <span aria-hidden="true" className={`inline-flex h-6 w-6 items-center justify-center rounded-full text-xs ${step.done ? "bg-emerald-600 text-white" : "bg-slate-200 dark:bg-slate-700"}`}>
                {step.done ? "✓" : i + 1}
              </span>
              {step.title}
              {step.done && <span className="sr-only">(erledigt)</span>}
            </p>
            <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">{step.text}</p>
            {!step.done && (
              <Link to={step.to} className="mt-2 inline-block text-sm font-medium text-sky-700 underline dark:text-sky-400">{step.action}</Link>
            )}
          </li>
        ))}
      </ol>
    </Card>
  );
}

const HEALTH_ORDER: Health[] = ["ok", "stale", "missing", "unknown", "inactive"];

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
          Für dein Administratorkonto ist keine Zwei-Faktor-Anmeldung eingerichtet. Richte sie unter
          „Mein Konto“ ein.
        </Alert>
      )}
      {summary.data && me?.role === "admin" && <SetupChecklist summary={summary.data} total={total} />}
      {summary.data && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Tile label="Assets" value={total} to="/assets" />
          <Tile label="Netze" value={summary.data.networks} to="/netze" />
          <Tile label="Discovery-Quellen" value={summary.data.sources ?? 0} to="/discovery" />
          <Tile label="Berichte" value={summary.data.reports ?? 0} to="/berichte" />
        </div>
      )}
      <PinnedCard />
      {summary.data?.update_available && (
        <Alert kind="info">
          Nexora {summary.data.update_available} ist verfügbar.{" "}
          {me?.role === "admin" ? (
            <Link to="/system" className="underline">Zum Update</Link>
          ) : (
            "Ein Administrator kann es unter Verwaltung › System installieren."
          )}
        </Alert>
      )}
      {summary.data && summary.data.workers_online === 0 && (
        <Alert kind="warning">
          Der Hintergrunddienst (Worker) läuft nicht: Discovery, Abfragen und Berichte bleiben liegen.{" "}
          <Link to="/system" className="underline">Systemstatus ansehen</Link>
        </Alert>
      )}
      <FailedJobs admin={me?.role === "admin"} />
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
              <li key={`${w.code}-${w.asset_id ?? w.record_id ?? i}`} className="flex flex-wrap items-start gap-2 py-1.5">
                <Badge tone={w.severity === "critical" ? "bad" : "warn"}>{w.severity === "critical" ? "Kritisch" : "Warnung"}</Badge>
                <span className="min-w-0 flex-1">
                  {w.asset_id && <Link to={`/assets/${w.asset_id}`} className="font-medium underline">{w.asset_name}</Link>}
                  {w.asset_id && ": "}
                  {w.record_id ? <Link to={`/doku/${w.record_id}`} className="underline">{w.message}</Link> : w.message}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
      {summary.data && total > 0 && (
        <div className="grid gap-4 lg:grid-cols-3">
          <Card title="Assets nach Typ">
            <PieChart
              label="Assets nach Typ"
              data={[...types].sort((a, b) => b[1] - a[1]).map(([t, n]): Slice => ({ key: t, label: ASSET_TYPE_LABEL[t], value: n }))}
            />
          </Card>
          <Card title="Betriebssysteme">
            <PieChart
              label="Assets je Betriebssystem"
              data={Object.entries(summary.data.os_counts ?? {}).map(([k, n]): Slice => ({ key: k, label: k, value: n }))}
              caption="Erkannt über SSH, Proxmox-Konfiguration und Gerätetyp"
            />
          </Card>
          <Card title="Erreichbarkeit">
            <PieChart
              label="Assets nach Erreichbarkeit"
              data={HEALTH_ORDER.map((h): Slice => ({ key: h, label: HEALTH_LABEL[h], value: summary.data?.health_counts?.[h] ?? 0, ...(STATUS_TONE[h] ? { tone: STATUS_TONE[h] } : {}) }))}
              caption="Letztes Lebenszeichen aus Discovery, SSH oder SNMP; „länger nicht gesehen“ ab 24 Stunden"
            />
          </Card>
        </div>
      )}
    </>
  );
}
