import SourceTabs from "../components/SourceTabs";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, errorMessage } from "../api/client";
import {
  CANDIDATE_TYPE_LABEL,
  DEFAULT_PORT,
  RUN_STATUS_LABEL,
  SOURCE_KIND_LABEL,
  fingerprintCommand,
  formatInterval,
  tokenCommands,
  type Candidate,
  type Probe,
  type RunStatus,
  type Source,
  type SourceKind,
  type TlsMode,
} from "../api/discovery";
import type { AssetPage } from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, DetailRow, Field, Select, formatDateTime } from "../components/ui";

function statusTone(status: RunStatus | null) {
  if (status === null) return "neutral" as const;
  return ({ succeeded: "good", partial: "warn", failed: "bad" } as const)[status];
}

// ------------------------------------------------------------------ Quellen

export function SourcesPage() {
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const sources = useQuery({
    queryKey: ["discovery", "sources"],
    queryFn: () => api.get<Source[]>("/discovery/sources"),
    refetchInterval: 30_000,
  });

  const run = async (source: Source) => {
    setError(null);
    try {
      const { job_id } = await api.post<{ job_id: string }>(`/discovery/sources/${source.id}/run`);
      await queryClient.invalidateQueries({ queryKey: ["discovery"] });
      navigate(`/jobs/${job_id}`);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const remove = async (source: Source) => {
    if (!window.confirm(`Quelle „${source.name}“ löschen? Gefundene Assets bleiben erhalten.`)) return;
    setError(null);
    try {
      await api.delete(`/discovery/sources/${source.id}`);
      await queryClient.invalidateQueries({ queryKey: ["discovery"] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">Quellen</h1>
        {admin && (
          <Link to="/discovery/neu" className="inline-flex h-10 items-center rounded-lg bg-sky-700 px-4 text-sm font-medium text-white hover:bg-sky-800">
            Quelle hinzufügen
          </Link>
        )}
      </div>
      <SourceTabs />
      {error && <Alert>{error}</Alert>}
      {sources.error && <Alert>{errorMessage(sources.error)}</Alert>}
      {sources.data?.length === 0 && (
        <Alert kind="info">
          Noch keine Quelle eingerichtet. Mit einer Proxmox-VE-Quelle werden Host, VMs und Container
          automatisch erfasst; eine PBS-Quelle ergänzt den Sicherungsstand jedes Gasts.
        </Alert>
      )}
      {sources.data?.map((s) => (
        <Card
          key={s.id}
          title={s.name}
          actions={
            <div className="flex flex-wrap items-center gap-2">
              {!s.enabled && <Badge>Deaktiviert</Badge>}
              <Badge tone={statusTone(s.last_status)}>
                {s.last_status ? RUN_STATUS_LABEL[s.last_status] : "Noch nicht abgefragt"}
              </Badge>
            </div>
          }
        >
          <dl className="divide-y divide-slate-200 dark:divide-slate-800">
            <DetailRow label="Art">{SOURCE_KIND_LABEL[s.kind]}</DetailRow>
            <DetailRow label="Adresse">{s.base_url}</DetailRow>
            <DetailRow label="Token">{s.token_id}</DetailRow>
            <DetailRow label="Zertifikat">
              {s.tls_mode === "pinned" ? (
                <span className="break-all font-mono text-xs">{s.tls_fingerprint}</span>
              ) : (
                "Prüfung über System-CAs"
              )}
            </DetailRow>
            <DetailRow label="Intervall">{formatInterval(s.interval_minutes)}</DetailRow>
            <DetailRow label="Neue Funde">{s.auto_accept ? "automatisch übernehmen" : "zur Freigabe"}</DetailRow>
            <DetailRow label="Letzte Abfrage">{formatDateTime(s.last_run_at)}</DetailRow>
            {s.last_message && <DetailRow label="Ergebnis">{s.last_message}</DetailRow>}
          </dl>
          {s.kind === "pbs" && (
            <p className="mt-3 text-sm text-amber-900 dark:text-amber-200">
              Hinweis: Läuft der PBS auf demselben Proxmox-Host wie die gesicherten Gäste, ist er keine unabhängige
              Sicherung. Empfohlen ist eine Kopie außer Haus (Sync-Job auf einen zweiten PBS oder Offsite-Ziel).
            </p>
          )}
          {s.pending_candidates > 0 && (
            <p className="mt-3 text-sm">
              <Link to="/discovery/freigabe" className="text-sky-700 underline dark:text-sky-400">
                {s.pending_candidates} Fund(e) warten auf Freigabe
              </Link>
            </p>
          )}
          {admin && (
            <div className="mt-4 flex flex-wrap gap-2">
              <Button onClick={() => run(s)} disabled={!s.enabled}>Jetzt abfragen</Button>
              <Button variant="secondary" onClick={() => navigate(`/discovery/${s.id}/bearbeiten`)}>Bearbeiten</Button>
              <Button variant="danger" onClick={() => remove(s)}>Löschen</Button>
            </div>
          )}
        </Card>
      ))}
    </>
  );
}

// ------------------------------------------------------------------ Formular

type FormState = {
  name: string;
  kind: SourceKind;
  base_url: string;
  token_id: string;
  token_secret: string;
  tls_mode: TlsMode;
  interval_minutes: string;
  enabled: boolean;
  auto_accept: boolean;
};

function Checkbox({ label, checked, onChange, hint }: { label: string; checked: boolean; onChange: (v: boolean) => void; hint?: string }) {
  return (
    <label className="flex items-start gap-2 text-sm">
      <input type="checkbox" className="mt-1 h-4 w-4" checked={checked} onChange={(e) => onChange(e.target.checked)} />
      <span>
        {label}
        {hint && <span className="block text-xs text-slate-600 dark:text-slate-400">{hint}</span>}
      </span>
    </label>
  );
}

function SourceForm({ existing }: { existing: Source | undefined }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<FormState>(() => ({
    name: existing?.name ?? "",
    kind: existing?.kind ?? "pve",
    base_url: existing?.base_url ?? "",
    token_id: existing?.token_id ?? "nexora@pve!discovery",
    token_secret: "",
    tls_mode: existing?.tls_mode ?? "pinned",
    interval_minutes: String(existing?.interval_minutes ?? 15),
    enabled: existing?.enabled ?? true,
    auto_accept: existing?.auto_accept ?? false,
  }));
  const [probe, setProbe] = useState<Probe | null>(null);
  const [confirmed, setConfirmed] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => setForm((f) => ({ ...f, [key]: value }));
  const urlChanged = !existing || form.base_url.trim() !== existing.base_url;
  // Ein neues Zertifikat ist nötig bei neuer Adresse oder Wechsel auf „festgelegt“.
  // Home Assistant darf über unverschlüsseltes HTTP angebunden werden
  const isHttp = form.kind === "homeassistant" && form.base_url.trim().toLowerCase().startsWith("http://");
  const needsProbe = !isHttp && form.tls_mode === "pinned" && (urlChanged || existing?.tls_mode !== "pinned");
  const fingerprint = probe?.fingerprint ?? (needsProbe ? null : existing?.tls_fingerprint ?? null);

  const changeKind = (kind: SourceKind) => {
    setForm((f) => ({
      ...f,
      kind,
      token_id:
        kind === "homeassistant"
          ? "nexora"
          : kind === "opnsense"
          ? f.token_id.includes("@") || f.token_id === "nexora" ? "" : f.token_id
          : f.token_id === `nexora@${f.kind}!discovery` || f.token_id === "" ? `nexora@${kind}!discovery` : f.token_id,
    }));
    setProbe(null);
    setConfirmed(false);
  };

  const runProbe = async () => {
    setError(null);
    setBusy(true);
    try {
      const result = await api.post<Probe>("/discovery/probe", { kind: form.kind, base_url: form.base_url });
      setProbe(result);
      set("base_url", result.base_url);
      setConfirmed(false);
    } catch (err) {
      setProbe(null);
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!isHttp && form.tls_mode === "pinned" && (!fingerprint || (needsProbe && !confirmed))) {
      setError("Bitte das Zertifikat prüfen und den Fingerabdruck bestätigen.");
      return;
    }
    const interval = Number(form.interval_minutes);
    const body: Record<string, unknown> = {
      name: form.name.trim(),
      base_url: form.base_url.trim(),
      token_id: form.token_id.trim(),
      tls_mode: isHttp ? "none" : form.tls_mode === "none" ? "system_ca" : form.tls_mode,
      tls_fingerprint: !isHttp && form.tls_mode === "pinned" ? fingerprint : null,
      interval_minutes: Number.isFinite(interval) ? interval : -1,
      enabled: form.enabled,
      auto_accept: form.auto_accept,
    };
    if (form.token_secret.trim()) body.token_secret = form.token_secret.trim();
    setBusy(true);
    try {
      if (existing) {
        await api.patch<Source>(`/discovery/sources/${existing.id}`, body, {
          headers: { "If-Match": `"${existing.version}"` },
        });
      } else {
        await api.post<Source>("/discovery/sources", { ...body, kind: form.kind });
      }
      await queryClient.invalidateQueries({ queryKey: ["discovery"] });
      navigate("/discovery");
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex flex-col gap-6" noValidate>
      {error && <Alert>{error}</Alert>}
      <Card title="Verbindung">
        <div className="grid gap-4 sm:grid-cols-2 items-end">
          <Select label="Art" value={form.kind} disabled={!!existing} onChange={(e) => changeKind(e.target.value as SourceKind)}>
            <option value="pve">{SOURCE_KIND_LABEL.pve}</option>
            <option value="pbs">{SOURCE_KIND_LABEL.pbs}</option>
            <option value="opnsense">{SOURCE_KIND_LABEL.opnsense}</option>
            <option value="homeassistant">{SOURCE_KIND_LABEL.homeassistant}</option>
          </Select>
          <Field label="Name" value={form.name} onChange={(e) => set("name", e.target.value)} required maxLength={100} />
          <Field
            label="Adresse"
            value={form.base_url}
            placeholder={`https://192.168.10.2:${DEFAULT_PORT[form.kind]}`}
            hint={`Nur https://host[:port], Standardport ${DEFAULT_PORT[form.kind]}. Am besten die IP-Adresse.`}
            onChange={(e) => {
              set("base_url", e.target.value);
              setProbe(null);
              setConfirmed(false);
            }}
            required
            inputMode="url"
            autoComplete="off"
          />
          <div className="flex items-end">
            <Button variant="secondary" onClick={runProbe} disabled={busy || !form.base_url.trim() || isHttp}>
              Zertifikat prüfen
            </Button>
          </div>
        </div>
      </Card>

      {isHttp ? (
        <Alert kind="warning">
          Die Verbindung zu Home Assistant ist unverschlüsselt. Das Token wird im Klartext übertragen und kann im Netz
          mitgelesen werden. Nutze HTTPS, wenn Home Assistant es anbietet.
        </Alert>
      ) : (
      <Card title="Zertifikat">
        <div className="flex flex-col gap-3 text-sm">
          <Select label="Prüfung" value={form.tls_mode} onChange={(e) => set("tls_mode", e.target.value as TlsMode)}>
            <option value="pinned">Zertifikat festlegen (Fingerabdruck) – für selbstsignierte Zertifikate</option>
            <option value="system_ca">Über System-CAs und Hostnamen – für ACME/öffentliche Zertifikate</option>
          </Select>
          {probe && (
            <dl className="divide-y divide-slate-200 dark:divide-slate-800">
              <DetailRow label="Fingerabdruck (SHA-256)"><span className="break-all font-mono text-xs">{probe.fingerprint}</span></DetailRow>
              <DetailRow label="Ausgestellt für">{probe.subject}</DetailRow>
              <DetailRow label="Aussteller">{probe.issuer}{probe.self_signed && " (selbstsigniert)"}</DetailRow>
              <DetailRow label="Gültig bis">{formatDateTime(probe.not_after)}</DetailRow>
              <DetailRow label="System-CAs">
                {probe.trusted_by_system ? <Badge tone="good">vertrauenswürdig</Badge> : <Badge tone="warn">nicht vertrauenswürdig</Badge>}
              </DetailRow>
            </dl>
          )}
          {form.tls_mode === "pinned" && probe && (
            <>
              <p>
                Vergleichen Sie den Fingerabdruck mit dem Wert auf dem Server (Oberfläche: Knoten → System → Zertifikate,
                oder auf der Konsole):
              </p>
              <code className="block break-all rounded bg-slate-100 p-2 font-mono text-xs dark:bg-slate-900">{fingerprintCommand(form.kind)}</code>
              {form.kind === "pve" && (
                <p className="text-xs text-slate-600 dark:text-slate-400">
                  Bei einem eigenen oder ACME-Zertifikat statt pve-ssl.pem die Datei pveproxy-ssl.pem verwenden.
                </p>
              )}
              <Checkbox label="Der Fingerabdruck stimmt mit dem Wert auf dem Server überein." checked={confirmed} onChange={setConfirmed} />
            </>
          )}
          {form.tls_mode === "pinned" && !probe && !needsProbe && fingerprint && (
            <p>Festgelegt: <span className="break-all font-mono text-xs">{fingerprint}</span></p>
          )}
          {form.tls_mode === "pinned" && !probe && needsProbe && (
            <p className="text-slate-600 dark:text-slate-400">Bitte zuerst „Zertifikat prüfen“.</p>
          )}
          {form.tls_mode === "system_ca" && probe && !probe.trusted_by_system && (
            <Alert>Das Zertifikat ist für die System-CAs nicht vertrauenswürdig: {probe.system_error}</Alert>
          )}
        </div>
      </Card>
      )}

      <Card title="API-Token (nur lesend)">
        <div className="grid gap-4 sm:grid-cols-2 items-end">
          <Field
            label={form.kind === "opnsense" ? "API-Key" : form.kind === "homeassistant" ? "Bezeichnung" : "Token-ID"}
            value={form.token_id}
            onChange={(e) => set("token_id", e.target.value)}
            hint={
              form.kind === "opnsense"
                ? "Wert „key“ aus der Schlüsseldatei"
                : form.kind === "homeassistant"
                ? "Frei wählbar, nur zur Wiedererkennung"
                : "Format benutzer@realm!tokenname"
            }
            autoComplete="off"
            required
          />
          <Field
            label={form.kind === "opnsense" ? "API-Secret" : form.kind === "homeassistant" ? "Langlebiges Zugangstoken" : "Token-Geheimnis"}
            type="password"
            value={form.token_secret}
            onChange={(e) => set("token_secret", e.target.value)}
            autoComplete="new-password"
            hint={existing ? "Leer lassen, um das gespeicherte Geheimnis zu behalten." : "Wird verschlüsselt gespeichert und nie wieder angezeigt."}
            required={!existing}
          />
        </div>
        <details className="mt-4 text-sm">
          <summary className="cursor-pointer font-medium">So legen Sie das Token an</summary>
          <p className="mt-2">
            {form.kind === "opnsense" || form.kind === "homeassistant"
              ? `In der Oberfläche von ${SOURCE_KIND_LABEL[form.kind]}:`
              : `Auf dem ${SOURCE_KIND_LABEL[form.kind]} als root ausführen. Das angezeigte Geheimnis hier eintragen:`}
          </p>
          <pre className="mt-2 overflow-x-auto rounded bg-slate-100 p-2 font-mono text-xs dark:bg-slate-900">{tokenCommands(form.kind)}</pre>
          {form.kind === "homeassistant" ? (
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">
              Home Assistant wird als ein Asset mit Details (Version, Integrationen, Bereiche, Geräte, Entitäten) geführt.
              Nexora liest nur und ändert nichts.
            </p>
          ) : form.kind === "opnsense" ? (
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">
              Die Bezeichnungen der Rechte unterscheiden sich je nach OPNsense-Version. Fehlt ein Recht, zeigt die Abfrage
              einen Hinweis, welcher Bereich nicht lesbar war. Nexora ändert an der OPNsense nichts.
            </p>
          ) : form.kind === "pve" ? (
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">
              Die Rolle PVEAuditor erlaubt nur Lesen. Für IP-Adressen von VMs über den Gast-Agent ist zusätzlich das Recht
              VM.GuestAgent.Audit (PVE 9) bzw. VM.Monitor (PVE 8) nötig; ohne dieses Recht fehlen nur die VM-Adressen.
            </p>
          ) : (
            <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">Die Rolle Audit erlaubt nur Lesen (Datastores, Sicherungen).</p>
          )}
        </details>
      </Card>

      <Card title="Ablauf">
        <div className="flex flex-col gap-4">
          <Field
            label="Intervall in Minuten"
            type="number"
            min={0}
            max={10080}
            value={form.interval_minutes}
            onChange={(e) => set("interval_minutes", e.target.value)}
            hint="5 bis 10080 Minuten; 0 = nur manuell."
          />
          <Checkbox label="Quelle aktiv" checked={form.enabled} onChange={(v) => set("enabled", v)} />
          <Checkbox
            label="Neue Funde automatisch übernehmen"
            hint="Sonst landen sie in der Freigabeliste. Funde, die zu einem vorhandenen Asset passen könnten, kommen immer zur Freigabe."
            checked={form.auto_accept}
            onChange={(v) => set("auto_accept", v)}
          />
        </div>
      </Card>

      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>{existing ? "Speichern" : "Anlegen"}</Button>
        <Button variant="secondary" onClick={() => navigate("/discovery")}>Abbrechen</Button>
      </div>
    </form>
  );
}

export function SourceFormPage() {
  const { id } = useParams();
  const source = useQuery({
    queryKey: ["discovery", "source", id],
    queryFn: () => api.get<Source>(`/discovery/sources/${id}`),
    enabled: !!id,
  });
  if (id && source.error) return <Alert>{errorMessage(source.error)}</Alert>;
  if (id && !source.data) return <p className="text-sm">Wird geladen …</p>;
  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">{id ? `Quelle „${source.data?.name}“ bearbeiten` : "Quelle hinzufügen"}</h1>
      <SourceForm key={source.data?.version ?? "neu"} existing={source.data} />
    </>
  );
}

// ------------------------------------------------------------------ Freigabeliste

type BulkResult = { id: string; name: string | null; ok: boolean; asset_id: string | null; error: string | null };

function LinkPicker({ candidate, onDone }: { candidate: Candidate; onDone: (assetId: string) => Promise<void> }) {
  const [query, setQuery] = useState(candidate.hostname ?? candidate.name);
  const [term, setTerm] = useState<string | null>(null);
  const [selected, setSelected] = useState(candidate.suggested_asset?.id ?? "");
  const results = useQuery({
    queryKey: ["assets", "pick", term],
    queryFn: () => api.get<AssetPage>("/assets", { query: { q: term ?? "", limit: 20 } }),
    enabled: term !== null,
  });
  const options = [
    ...(candidate.suggested_asset ? [candidate.suggested_asset] : []),
    ...(results.data?.items ?? []).filter((a) => a.id !== candidate.suggested_asset?.id),
  ];
  return (
    <div className="mt-3 flex flex-col gap-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Asset suchen" value={query} onChange={(e) => setQuery(e.target.value)} />
        <Button variant="secondary" onClick={() => setTerm(query)}>Suchen</Button>
      </div>
      <Select label="Zuordnen zu" value={selected} onChange={(e) => setSelected(e.target.value)}>
        <option value="">– bitte wählen –</option>
        {options.map((a) => (
          <option key={a.id} value={a.id}>{a.name}</option>
        ))}
      </Select>
      <div>
        <Button disabled={!selected} onClick={() => onDone(selected)}>Zuordnen</Button>
      </div>
    </div>
  );
}

export function CandidatesPage() {
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const queryClient = useQueryClient();
  const [view, setView] = useState<"pending" | "ignored">("pending");
  const [linking, setLinking] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [message, setMessage] = useState<{ kind: "error" | "success"; text: string } | null>(null);
  const candidates = useQuery({
    queryKey: ["discovery", "candidates", view],
    queryFn: () => api.get<Candidate[]>("/discovery/candidates", { query: { status: view } }),
  });

  const act = async (action: () => Promise<unknown>, success: string) => {
    setMessage(null);
    try {
      await action();
      setLinking(null);
      setMessage({ kind: "success", text: success });
      await queryClient.invalidateQueries({ queryKey: ["discovery"] });
      await queryClient.invalidateQueries({ queryKey: ["system", "summary"] });
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };

  const items = candidates.data ?? [];
  const selectable = admin && view === "pending";
  const chosen = items.filter((c) => selected.has(c.id)).map((c) => c.id);
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const bulk = async (action: "accept" | "ignore", ids: string[]) => {
    if (ids.length === 0) return;
    setMessage(null);
    try {
      const results = await api.post<BulkResult[]>("/discovery/candidates/bulk", { action, ids });
      const ok = results.filter((r) => r.ok).length;
      const failed = results.filter((r) => !r.ok);
      const verb = action === "accept" ? "übernommen" : "ignoriert";
      setSelected(new Set());
      setMessage(
        failed.length
          ? { kind: "error", text: `${ok} ${verb}, ${failed.length} fehlgeschlagen: ${failed.map((r) => `${r.name ?? r.id}: ${r.error}`).join("; ")}` }
          : { kind: "success", text: `${ok} Fund(e) ${verb}.` },
      );
      await queryClient.invalidateQueries({ queryKey: ["discovery"] });
      await queryClient.invalidateQueries({ queryKey: ["system", "summary"] });
      await queryClient.invalidateQueries({ queryKey: ["assets"] });
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Freigabeliste</h1>
<div className="flex">
      <Select label="Anzeigen" value={view} onChange={(e) => { setView(e.target.value as "pending" | "ignored"); setSelected(new Set()); }}>
        <option value="pending">Neue Funde</option>
        <option value="ignored">Ignorierte Funde</option>
      </Select>
      </div>
      {message && <Alert kind={message.kind}>{message.text}</Alert>}
      {selectable && items.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="secondary" onClick={() => setSelected(chosen.length === items.length ? new Set() : new Set(items.map((c) => c.id)))}>
            {chosen.length === items.length ? "Auswahl aufheben" : "Alle auswählen"}
          </Button>
          <Button disabled={chosen.length === 0} onClick={() => bulk("accept", chosen)}>
            Ausgewählte übernehmen ({chosen.length})
          </Button>
          <Button variant="ghost" disabled={chosen.length === 0} onClick={() => bulk("ignore", chosen)}>
            Ausgewählte ignorieren
          </Button>
          <Button
            variant="secondary"
            onClick={() => {
              if (window.confirm(`Alle ${items.length} Funde als neue Assets übernehmen?`)) void bulk("accept", items.map((c) => c.id));
            }}
          >
            Alle übernehmen
          </Button>
        </div>
      )}
      {candidates.error && <Alert>{errorMessage(candidates.error)}</Alert>}
      {candidates.data?.length === 0 && (
        <p className="text-sm text-slate-600 dark:text-slate-400">
          {view === "pending" ? "Keine neuen Funde." : "Keine ignorierten Funde."}
        </p>
      )}
      <ul className="flex flex-col gap-3">
        {items.map((c) => (
          <li key={c.id} className="rounded-xl border border-slate-200 p-4 dark:border-slate-800">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-3">
                {selectable && (
                  <input
                    type="checkbox"
                    className="h-5 w-5"
                    aria-label={`${c.name} auswählen`}
                    checked={selected.has(c.id)}
                    onChange={() => toggle(c.id)}
                  />
                )}
                <h2 className="text-lg font-medium">{c.name}</h2>
              </div>
              <Badge tone="info">{CANDIDATE_TYPE_LABEL[c.asset_type] ?? c.asset_type}</Badge>
            </div>
            <dl className="mt-2 divide-y divide-slate-200 dark:divide-slate-800">
              <DetailRow label="Quelle">{c.source_name}</DetailRow>
              {(typeof c.facts["pve.vmid"] === "number" || typeof c.facts["pve.vmid"] === "string") && (
                <DetailRow label={c.asset_type === "lxc" ? "Container-ID" : c.asset_type === "vm" ? "VM-ID" : "ID"}>
                  <span className="font-mono">{String(c.facts["pve.vmid"])}</span>
                  {typeof c.facts["pve.node"] === "string" && (
                    <span className="ml-2 text-xs text-slate-600 dark:text-slate-400">auf {c.facts["pve.node"]}</span>
                  )}
                </DetailRow>
              )}
              {c.hostname && <DetailRow label="Hostname">{c.hostname}</DetailRow>}
              <DetailRow label="IP-Adressen">{c.addresses.join(", ") || "–"}</DetailRow>
              <DetailRow label="MAC-Adressen"><span className="font-mono text-xs">{c.macs.join(", ") || "–"}</span></DetailRow>
              {typeof c.facts["pve.status"] === "string" && <DetailRow label="Zustand">{c.facts["pve.status"]}</DetailRow>}
              <DetailRow label="Zuletzt gesehen">{formatDateTime(c.last_seen_at)}</DetailRow>
            </dl>
            {c.suggested_asset && (
              <p className="mt-2 text-sm">
                Passt möglicherweise zu{" "}
                <Link to={`/assets/${c.suggested_asset.id}`} className="text-sky-700 underline dark:text-sky-400">{c.suggested_asset.name}</Link>{" "}
                ({c.suggestion_reason}).
              </p>
            )}
            {admin && view === "pending" && (
              <div className="mt-3 flex flex-wrap gap-2">
                <Button onClick={() => act(() => api.post(`/discovery/candidates/${c.id}/accept`), `„${c.name}“ als neues Asset übernommen.`)}>
                  Als neues Asset übernehmen
                </Button>
                <Button variant="secondary" onClick={() => setLinking(linking === c.id ? null : c.id)}>
                  Vorhandenem Asset zuordnen
                </Button>
                <Button variant="ghost" onClick={() => act(() => api.post(`/discovery/candidates/${c.id}/ignore`), `„${c.name}“ wird ignoriert.`)}>
                  Ignorieren
                </Button>
              </div>
            )}
            {admin && view === "ignored" && (
              <div className="mt-3">
                <Button variant="secondary" onClick={() => act(() => api.post(`/discovery/candidates/${c.id}/restore`), `„${c.name}“ ist wieder in der Freigabeliste.`)}>
                  Wieder anzeigen
                </Button>
              </div>
            )}
            {linking === c.id && (
              <LinkPicker
                candidate={c}
                onDone={(assetId) => act(() => api.post(`/discovery/candidates/${c.id}/link`, { asset_id: assetId }), `„${c.name}“ zugeordnet.`)}
              />
            )}
          </li>
        ))}
      </ul>
    </>
  );
}
