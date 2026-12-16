/** PDF-Berichte: Gesamtbericht erstellen, herunterladen, löschen. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, errorMessage } from "../api/client";
import { formatBytes } from "../api/discovery";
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

/** Startet einen Bericht und öffnet den Job. */
export function useStartReport() {
  const navigate = useNavigate();
  const [error, setError] = useState<string | null>(null);
  const start = async (body: { scope: "all" } | { scope: "asset"; asset_id: string }) => {
    setError(null);
    try {
      const { job_id } = await api.post<{ job_id: string }>("/reports", body);
      navigate(`/jobs/${job_id}`);
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  return { start, error };
}

export default function ReportsPage() {
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const queryClient = useQueryClient();
  const reports = useQuery({ queryKey: ["reports"], queryFn: () => api.get<ReportEntry[]>("/reports") });
  const { start, error: startError } = useStartReport();
  const [error, setError] = useState<string | null>(null);

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Berichte</h1>
      <Card
        title="PDF-Berichte"
        actions={admin ? <Button onClick={() => start({ scope: "all" })}>Gesamtbericht erstellen</Button> : undefined}
      >
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
          Der Gesamtbericht enthält alle Assets, Netze, Verbindungen, Dienste, Zugangsverweise (ohne Passwörter) und die
          Dokumentation. Er wird zusätzlich wöchentlich automatisch erstellt; Berichte für einzelne Assets startest du auf
          der Seite des Assets. Ältere Berichte löscht Nexora nach der eingestellten Aufbewahrungsfrist.
        </p>
        {(startError || error) && <div className="mb-3"><Alert>{startError ?? error}</Alert></div>}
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
                  className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                >
                  Herunterladen
                </a>
                {admin && (
                  <Button
                    variant="ghost"
                    className="min-h-8 px-2"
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
