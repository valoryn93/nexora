import SourceTabs from "../components/SourceTabs";
/** Netzwerkscan (TCP-Verbindungsaufbau) für private Netze. */
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, errorMessage } from "../api/client";
import type { JobDetail, Network } from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Alert, Button, Card, Field, Select } from "../components/ui";

const DEFAULT_PORTS = "21, 22, 23, 25, 53, 80, 139, 443, 445, 631, 1883, 3389, 5000, 5900, 8006, 8007, 8080, 8123, 8443, 9100";

export default function ScanPage() {
  const { me } = useAuth();
  const navigate = useNavigate();
  const networks = useQuery({ queryKey: ["networks"], queryFn: () => api.get<Network[]>("/networks") });
  const [cidr, setCidr] = useState("");
  const [ports, setPorts] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  // Nach dem Start bleibt die Seite stehen und zeigt den Fortschritt; danach geht es zu den Clients.
  const job = useQuery({
    queryKey: ["jobs", jobId],
    queryFn: () => api.get<JobDetail>(`/jobs/${jobId}`),
    enabled: jobId !== null,
    refetchInterval: (q) => (q.state.data && !["queued", "running"].includes(q.state.data.job.status) ? false : 1500),
  });
  const current = job.data?.job;
  useEffect(() => {
    if (current?.status === "succeeded") {
      const since = current.started_at ?? current.created_at;
      navigate(`/clients?scan=${encodeURIComponent(since)}`);
    }
  }, [current, navigate]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    const list = ports.split(/[\s,;]+/).filter(Boolean).map(Number);
    if (list.some((p) => !Number.isInteger(p))) {
      setError("Ports als Zahlen, getrennt durch Komma.");
      return;
    }
    try {
      const { job_id } = await api.post<{ job_id: string }>("/scan", { cidr: cidr.trim(), ports: list.length ? list : null });
      setJobId(job_id);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Quellen</h1>
      <SourceTabs />
      <Card title="So funktioniert der Scan">
        <p className="text-sm">
          Nexora versucht je Adresse eine TCP-Verbindung zu typischen Ports aufzubauen. Antwortet ein Port – auch mit
          „abgelehnt“ –, gilt das Gerät als erreichbar. Geräte, die jede Anfrage verwerfen, bleiben unsichtbar. Gescannt
          werden nur private Netze bis /22. Ein Scan kann von Intrusion-Detection-Systemen als Angriff gewertet werden.
          Ergebnisse erscheinen unter <Link to="/clients" className="underline">Clients</Link>.
        </p>
      </Card>
      {me?.role !== "admin" ? (
        <Alert kind="info">Einen Scan starten können nur Administratoren.</Alert>
      ) : (
        <Card title="Scan starten">
          {error && <div className="mb-3"><Alert>{error}</Alert></div>}
          <form onSubmit={submit} className="grid gap-3 sm:grid-cols-2 items-end">
            <Select label="Netz aus dem Bestand" value="" onChange={(e) => setCidr(e.target.value)}>
              <option value="">– übernehmen –</option>
              {networks.data?.map((n) => <option key={n.id} value={n.cidr}>{n.name} ({n.cidr})</option>)}
            </Select>
            <Field label="Netzbereich" value={cidr} onChange={(e) => setCidr(e.target.value)} hint="CIDR, höchstens /22" required />
            <Field label="Ports" value={ports} onChange={(e) => setPorts(e.target.value)} hint={`Leer = Standard: ${DEFAULT_PORTS}`} />
            <div className="flex items-end"><Button type="submit" disabled={!cidr.trim() || (current !== undefined && ["queued", "running"].includes(current.status))}>Scan starten</Button></div>
          </form>
          {current && (
            <div className="mt-4" aria-live="polite">
              {["queued", "running"].includes(current.status) && (
                <Alert kind="info">
                  Scan läuft ({current.progress} %). Danach geht es automatisch zu den gefundenen Geräten.
                  <progress className="mt-2 block h-2 w-full" max={100} value={current.progress} />
                </Alert>
              )}
              {["failed", "cancelled", "interrupted"].includes(current.status) && (
                <Alert>
                  Der Scan ist nicht durchgelaufen{current.error ? `: ${current.error}` : "."}{" "}
                  <Link to={`/jobs/${current.id}`} className="underline">Protokoll ansehen</Link>
                </Alert>
              )}
            </div>
          )}
        </Card>
      )}
    </>
  );
}
