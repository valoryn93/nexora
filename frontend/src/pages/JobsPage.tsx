import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, errorMessage } from "../api/client";
import {
  JOB_STATUS_LABEL,
  formatValue,
  type Job,
  type JobDetail,
  type JobKind,
  type JobPage,
  type JobStatus,
} from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, DetailRow, Select, formatDateTime } from "../components/ui";

export function jobTone(status: JobStatus) {
  return ({ queued: "neutral", running: "info", succeeded: "good", failed: "bad", cancelled: "neutral", interrupted: "warn" } as const)[status];
}

const ACTIVE: JobStatus[] = ["queued", "running"];

export function JobsPage() {
  const { me } = useAuth();
  const navigate = useNavigate();
  const [status, setStatus] = useState<JobStatus | "">("");
  const [error, setError] = useState<string | null>(null);
  const kinds = useQuery({ queryKey: ["jobs", "kinds"], queryFn: () => api.get<JobKind[]>("/jobs/kinds") });
  const jobs = useInfiniteQuery({
    queryKey: ["jobs", status],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) => api.get<JobPage>("/jobs", { query: { status, limit: 50, cursor: pageParam } }),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    // Solange Jobs laufen, alle 3 Sekunden aktualisieren.
    refetchInterval: (q) =>
      q.state.data?.pages.some((p) => p.items.some((j) => ACTIVE.includes(j.status))) ? 3000 : false,
  });
  const items = jobs.data?.pages.flatMap((p) => p.items) ?? [];

  const start = async (kind: string) => {
    setError(null);
    try {
      const job = await api.post<Job>("/jobs", { kind });
      navigate(`/jobs/${job.id}`);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Jobs</h1>
      {error && <Alert>{error}</Alert>}
      {me?.role === "admin" && (
        <Card title="Job starten">
          <div className="flex flex-wrap gap-2">
            {kinds.data?.filter((k) => k.manual).map((k) => (
              <Button key={k.kind} variant="secondary" onClick={() => start(k.kind)}>
                {k.label}
              </Button>
            ))}
          </div>
        </Card>
      )}
      <Card
        title="Verlauf"
        actions={
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as JobStatus | "")}>
            <option value="">Alle</option>
            {Object.entries(JOB_STATUS_LABEL).map(([v, l]) => (
              <option key={v} value={v}>{l}</option>
            ))}
          </Select>
        }
      >
        {jobs.error && <Alert>{errorMessage(jobs.error)}</Alert>}
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {items.map((j) => (
            <li key={j.id}>
              <Link to={`/jobs/${j.id}`} className="flex flex-wrap items-center justify-between gap-2 py-3 hover:bg-slate-50 dark:hover:bg-slate-900">
                <div>
                  <p className="font-medium">{j.label}</p>
                  <p className="text-sm text-slate-600 dark:text-slate-400">
                    {formatDateTime(j.created_at)}
                    {j.attempts > 1 && ` · Versuch ${j.attempts}`}
                  </p>
                </div>
                <Badge tone={jobTone(j.status)}>{JOB_STATUS_LABEL[j.status]}</Badge>
              </Link>
            </li>
          ))}
          {!jobs.isPending && items.length === 0 && <li className="py-3 text-sm text-slate-600">Keine Jobs.</li>}
        </ul>
        {jobs.hasNextPage && (
          <div className="mt-3">
            <Button variant="secondary" onClick={() => jobs.fetchNextPage()}>Ältere laden</Button>
          </div>
        )}
      </Card>
    </>
  );
}

export function JobDetailPage() {
  const { id = "" } = useParams();
  const { me } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const detail = useQuery({
    queryKey: ["job", id],
    queryFn: () => api.get<JobDetail>(`/jobs/${id}`),
    refetchInterval: (q) => (q.state.data && ACTIVE.includes(q.state.data.job.status) ? 2000 : false),
  });

  if (detail.isPending) return <p className="text-sm">Wird geladen …</p>;
  if (detail.error) return <Alert>{errorMessage(detail.error)}</Alert>;
  const { job, logs } = detail.data;
  const admin = me?.role === "admin";

  const act = async (action: "cancel" | "retry") => {
    setError(null);
    try {
      const result = await api.post<Job>(`/jobs/${job.id}/${action}`);
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
      if (action === "retry") navigate(`/jobs/${result.id}`);
      else await queryClient.invalidateQueries({ queryKey: ["job", id] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <>
      <div>
        <p className="text-sm"><Link to="/jobs" className="text-sky-700 underline dark:text-sky-400">Jobs</Link></p>
        <h1 className="text-2xl font-semibold tracking-tight">{job.label}</h1>
      </div>
      {error && <Alert>{error}</Alert>}
      {job.status === "interrupted" && (
        <Alert kind="info">
          Der Job wurde durch einen Ausfall unterbrochen und wird nicht automatisch wiederholt. Bitte den Zustand
          prüfen und den Job bei Bedarf neu starten.
        </Alert>
      )}
      <Card
        title="Status"
        actions={
          admin ? (
            <div className="flex gap-2">
              {ACTIVE.includes(job.status) && (
                <Button variant="danger" onClick={() => act("cancel")} disabled={job.cancel_requested}>
                  {job.cancel_requested ? "Abbruch angefordert" : "Abbrechen"}
                </Button>
              )}
              {["failed", "interrupted", "cancelled"].includes(job.status) && (
                <Button variant="secondary" onClick={() => act("retry")}>Erneut starten</Button>
              )}
            </div>
          ) : undefined
        }
      >
        <dl className="divide-y divide-slate-200 dark:divide-slate-800">
          <DetailRow label="Status"><Badge tone={jobTone(job.status)}>{JOB_STATUS_LABEL[job.status]}</Badge></DetailRow>
          <DetailRow label="Fortschritt">
            {/* Natives Element statt Inline-Style (Content Security Policy) */}
            <progress className="h-2 w-full max-w-xs accent-sky-600" value={job.progress} max={100} aria-label="Fortschritt">
              {job.progress} %
            </progress>
          </DetailRow>
          <DetailRow label="Versuche">{job.attempts} von {job.max_attempts}{job.idempotent ? "" : " (keine automatische Wiederholung)"}</DetailRow>
          <DetailRow label="Erstellt">{formatDateTime(job.created_at)}</DetailRow>
          <DetailRow label="Gestartet">{formatDateTime(job.started_at)}</DetailRow>
          <DetailRow label="Beendet">{formatDateTime(job.finished_at)}</DetailRow>
          <DetailRow label="Worker">{formatValue(job.worker_id)}</DetailRow>
          {job.error && <DetailRow label="Fehler"><span className="text-red-700 dark:text-red-400">{job.error}</span></DetailRow>}
          {job.result && <DetailRow label="Ergebnis">{formatValue(job.result)}</DetailRow>}
        </dl>
      </Card>
      <Card title="Protokoll">
        <ol className="max-h-[28rem] overflow-y-auto rounded-lg bg-slate-950 p-3 font-mono text-xs text-slate-100">
          {logs.map((l) => (
            <li key={l.id} className={l.level === "error" ? "text-red-300" : l.level === "warning" ? "text-amber-300" : ""}>
              <span className="text-slate-400">{new Date(l.logged_at).toLocaleTimeString("de-DE")}</span> {l.message}
            </li>
          ))}
          {logs.length === 0 && <li className="text-slate-400">Noch keine Einträge.</li>}
        </ol>
      </Card>
    </>
  );
}
