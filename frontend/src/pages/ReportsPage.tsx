/** PDF-Berichte: Gesamtbericht erstellen, herunterladen, löschen. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, errorMessage } from "../api/client";
import { formatBytes } from "../api/discovery";
import type { Job } from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, formatDateTime } from "../components/ui";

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

  const start = async (body: { scope: "all" } | { scope: "asset"; asset_id: string }) => {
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
        ? "Bericht fertig – er steht unter Verwaltung › Berichte zum Herunterladen bereit."
        : `Bericht fehlgeschlagen: ${job.data?.error ?? "unbekannter Fehler"}`;
  return { start, error, running, message, failed: status !== undefined && !["queued", "running", "succeeded"].includes(status), jobId };
}

export default function ReportsPage() {
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const queryClient = useQueryClient();
  const reports = useQuery({ queryKey: ["reports"], queryFn: () => api.get<ReportEntry[]>("/reports") });
  const report = useStartReport();
  const [error, setError] = useState<string | null>(null);

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Berichte</h1>
      <Card
        title="PDF-Berichte"
        actions={
          admin ? (
            <Button onClick={() => report.start({ scope: "all" })} disabled={report.running}>
              {report.running ? "Wird erstellt …" : "Gesamtbericht erstellen"}
            </Button>
          ) : undefined
        }
      >
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
          Der Gesamtbericht enthält alle Assets, Netze, Verbindungen, Dienste, Zugangsverweise (ohne Passwörter) und die
          Dokumentation. Er wird zusätzlich wöchentlich automatisch erstellt; Berichte für einzelne Assets startest du auf
          der Seite des Assets. Ältere Berichte löscht Nexora nach der eingestellten Aufbewahrungsfrist.
        </p>
        {(report.error || error) && <div className="mb-3"><Alert>{report.error ?? error}</Alert></div>}
        {report.message && (
          <div className="mb-3">
            <Alert kind={report.failed ? "error" : report.running ? "info" : "success"}>{report.message}</Alert>
          </div>
        )}
        {reports.error && <Alert>{errorMessage(reports.error)}</Alert>}
        {reports.data?.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">Noch keine Berichte.</p>}
        <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
          {reports.data?.map((r) => (
            <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <div className="min-w-0">
                <p className="font-medium">
                  {r.title} <Badge>{r.scope === "all" ? "Gesamt" : "Asset"}</Badge>
                </p>
                <p className="text-xs text-slate-600 dark:text-slate-400">
                  {formatDateTime(r.created_at)} · {formatBytes(r.size_bytes)}
                  {r.asset_id && <> · <Link to={`/assets/${r.asset_id}`} className="underline">Asset öffnen</Link></>}
                </p>
              </div>
              <div className="flex gap-1">
                <a
                  href={downloadUrl(r.id)}
                  download={r.filename}
                  className="inline-flex h-8 items-center rounded-lg border border-slate-300 px-3 text-sm hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                >
                  Herunterladen
                </a>
                {admin && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={async () => {
                      if (!window.confirm(`Bericht ${r.filename} löschen?`)) return;
                      setError(null);
                      try {
                        await api.delete(`/reports/${r.id}`);
                        await queryClient.invalidateQueries({ queryKey: ["reports"] });
                      } catch (err) {
                        setError(errorMessage(err));
                      }
                    }}
                  >
                    Löschen
                  </Button>
                )}
              </div>
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}
