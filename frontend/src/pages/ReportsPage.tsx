/** PDF-Berichte: Gesamtbericht erstellen, herunterladen, löschen. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, errorMessage } from "../api/client";
import { formatBytes } from "../api/discovery";
import type { Job } from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, formatDateTime } from "../components/ui";
import { confirmDialog } from "../components/confirm";
import { EmergencyExportCard } from "./KnowledgePages";

export type ReportEntry = {
  id: string;
  scope: "all" | "asset";
  asset_id: string | null;
  title: string;
  filename: string;
  size_bytes: number;
  created_at: string;
};

export const downloadUrl = (id: string) => `/api/v1/reports/${id}/download`;
/** Vorschau im Browser (neuer Tab); der Bericht wird dafür inline ausgeliefert. */
export const previewUrl = (id: string) => `/api/v1/reports/${id}/download?inline=true`;

type Detail = "compact" | "full";

/** Startet einen Bericht; die Seite bleibt, der Fortschritt wird abgefragt. */
export function useStartReport() {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const job = useQuery({
    queryKey: ["jobs", jobId],
    queryFn: async () => (await api.get<{ job: Job }>(`/jobs/${jobId}`)).job,
    enabled: jobId !== null,
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return status === undefined || status === "queued" || status === "running" ? 1500 : false;
    },
  });
  const status = job.data?.status;
  useEffect(() => {
    if (status === "succeeded") void queryClient.invalidateQueries({ queryKey: ["reports"] });
  }, [status, queryClient]);

  const start = async (body: { scope: "all"; detail?: Detail } | { scope: "asset"; asset_id: string }) => {
    setError(null);
    try {
      const { job_id } = await api.post<{ job_id: string }>("/reports", body);
      setJobId(job_id);
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  const running = jobId !== null && (status === undefined || status === "queued" || status === "running");
  const message = !jobId
    ? null
    : running
      ? `Bericht wird erstellt … ${job.data?.progress ?? 0} %`
      : status === "succeeded"
        ? "Bericht fertig."
        : `Bericht fehlgeschlagen: ${job.data?.error ?? "unbekannter Fehler"}`;
  const reportId = typeof job.data?.result?.report_id === "string" ? job.data.result.report_id : null;
  return { start, error, running, message, failed: status !== undefined && !["queued", "running", "succeeded"].includes(status), jobId, reportId };
}

const LINK = "inline-flex h-8 items-center rounded-lg border border-slate-300 px-3 text-sm hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800";

export default function ReportsPage() {
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const queryClient = useQueryClient();
  const reports = useQuery({ queryKey: ["reports"], queryFn: () => api.get<ReportEntry[]>("/reports") });
  const report = useStartReport();
  const [detail, setDetail] = useState<Detail>("full");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const items = reports.data ?? [];
  const chosen = items.filter((r) => selected.has(r.id));

  const remove = async (list: ReportEntry[]) => {
    if (list.length === 0) return;
    const ok = await confirmDialog({
      title: list.length === 1 ? "Bericht löschen?" : `${list.length} Berichte löschen?`,
      details: list.map((r) => `${r.title} (${formatDateTime(r.created_at)})`),
      confirmLabel: "Löschen",
      danger: true,
    });
    if (!ok) return;
    setError(null);
    setNotice(null);
    try {
      const result = await api.post<{ deleted: number; errors: string[] }>("/reports/bulk-delete", { ids: list.map((r) => r.id) });
      setSelected(new Set());
      if (result.errors.length) setError(result.errors.join(" "));
      if (result.deleted) setNotice(`${result.deleted} Bericht(e) gelöscht.`);
      await queryClient.invalidateQueries({ queryKey: ["reports"] });
      await queryClient.invalidateQueries({ queryKey: ["system", "summary"] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Berichte</h1>
      {admin && (
        <Card title="Gesamtbericht erstellen">
          <fieldset className="grid gap-2 sm:grid-cols-2">
            <legend className="sr-only">Umfang</legend>
            {([
              ["compact", "Kurzfassung", "Überblick, Hinweise, Inventartabelle, Netze und Verbindungen – wenige Seiten."],
              ["full", "Vollständig", "Zusätzlich ein Steckbrief je Asset mit Schnittstellen, Diensten, Zugängen und Dokumentation."],
            ] as const).map(([value, label, text]) => (
              <label key={value} className={`flex cursor-pointer gap-3 rounded-lg border p-3 ${detail === value ? "border-sky-500 bg-sky-50 dark:border-sky-700 dark:bg-sky-950" : "border-slate-200 dark:border-slate-800"}`}>
                <input type="radio" name="detail" className="mt-1" checked={detail === value} onChange={() => setDetail(value)} />
                <span>
                  <span className="block text-sm font-medium">{label}</span>
                  <span className="block text-sm text-slate-600 dark:text-slate-400">{text}</span>
                </span>
              </label>
            ))}
          </fieldset>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <Button onClick={() => report.start({ scope: "all", detail })} disabled={report.running}>
              {report.running ? "Wird erstellt …" : "Bericht erstellen"}
            </Button>
            <span className="text-sm text-slate-600 dark:text-slate-400">
              Passwörter stehen nie im Bericht. Berichte für einzelne Assets startest du auf der Seite des Assets.
            </span>
          </div>
          {report.error && <div className="mt-3"><Alert>{report.error}</Alert></div>}
          {report.message && (
            <div className="mt-3">
              <Alert kind={report.failed ? "error" : report.running ? "info" : "success"}>
                {report.message}{" "}
                {report.reportId && (
                  <>
                    <a href={previewUrl(report.reportId)} target="_blank" rel="noopener noreferrer" className="underline">Ansehen</a>
                    {" · "}
                    <a href={downloadUrl(report.reportId)} className="underline">Herunterladen</a>
                  </>
                )}
              </Alert>
            </div>
          )}
        </Card>
      )}
      <Card
        title={`Vorhandene Berichte${items.length ? ` (${items.length})` : ""}`}
        actions={
          admin && items.length > 0 ? (
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" size="sm" onClick={() => setSelected(chosen.length === items.length ? new Set() : new Set(items.map((r) => r.id)))}>
                {chosen.length === items.length ? "Auswahl aufheben" : "Alle auswählen"}
              </Button>
              <Button variant="danger" size="sm" disabled={chosen.length === 0} onClick={() => remove(chosen)}>
                Ausgewählte löschen ({chosen.length})
              </Button>
            </div>
          ) : undefined
        }
      >
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
          Der vollständige Gesamtbericht entsteht zusätzlich wöchentlich automatisch. Ältere Berichte löscht Nexora nach der
          eingestellten Aufbewahrungsfrist.
        </p>
        {error && <div className="mb-3"><Alert>{error}</Alert></div>}
        {notice && <div className="mb-3"><Alert kind="success">{notice}</Alert></div>}
        {reports.error && <Alert>{errorMessage(reports.error)}</Alert>}
        {items.length === 0 && !reports.isPending && <p className="text-sm text-slate-600 dark:text-slate-400">Noch keine Berichte.</p>}
        <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
          {items.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <div className="flex min-w-0 items-start gap-3">
                {admin && (
                  <input
                    type="checkbox"
                    className="mt-1 h-4 w-4"
                    aria-label={`${r.title} vom ${formatDateTime(r.created_at)} auswählen`}
                    checked={selected.has(r.id)}
                    onChange={() => setSelected((prev) => {
                      const next = new Set(prev);
                      if (next.has(r.id)) next.delete(r.id);
                      else next.add(r.id);
                      return next;
                    })}
                  />
                )}
                <div className="min-w-0">
                  <p className="font-medium">
                    {r.title} <Badge>{r.scope === "all" ? "Gesamt" : "Asset"}</Badge>
                  </p>
                  <p className="text-xs text-slate-600 dark:text-slate-400">
                    {formatDateTime(r.created_at)} · {formatBytes(r.size_bytes)}
                    {r.asset_id && <> · <Link to={`/assets/${r.asset_id}`} className="underline">Asset öffnen</Link></>}
                  </p>
                </div>
              </div>
              <div className="flex flex-wrap gap-1">
                <a href={previewUrl(r.id)} target="_blank" rel="noopener noreferrer" className={LINK}>Ansehen</a>
                <a href={downloadUrl(r.id)} download={r.filename} className={LINK}>Herunterladen</a>
                {admin && <Button variant="ghost" size="sm" onClick={() => remove([r])}>Löschen</Button>}
              </div>
            </li>
          ))}
        </ul>
      </Card>
      <EmergencyExportCard />
    </>
  );
}
