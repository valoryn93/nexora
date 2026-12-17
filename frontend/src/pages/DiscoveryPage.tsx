import SourceTabs from "../components/SourceTabs";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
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
import { confirmDialog } from "../components/confirm";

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

  const location = useLocation();
  const [notice, setNotice] = useState<string | null>((location.state as { notice?: string } | null)?.notice ?? null);
  const runAll = async () => {
    setError(null);
    setNotice(null);
    try {
      const { job_ids, skipped } = await api.post<{ job_ids: string[]; skipped: number }>("/discovery/run-all");
      await queryClient.invalidateQueries({ queryKey: ["discovery"] });
      setNotice(
        `${job_ids.length} Abfrage(n) gestartet${skipped ? `, ${skipped} lief(en) bereits` : ""}. ` +
          "Neue Funde erscheinen in der Freigabeliste.",
      );
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  const enabledCount = sources.data?.filter((s) => s.enabled).length ?? 0;

  const remove = async (source: Source) => {
    if (!(await confirmDialog({ title: `Quelle „${source.name}“ löschen?`, message: "Gefundene Assets bleiben erhalten.", confirmLabel: "Löschen", danger: true }))) return;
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
          <div className="flex flex-wrap gap-2">
            {enabledCount > 0 && (
              <Button variant="secondary" onClick={runAll}>Alle Quellen jetzt abfragen</Button>
            )}
            <Link to="/discovery/neu" className="inline-flex h-10 items-center rounded-lg bg-sky-700 px-4 text-sm font-medium text-white hover:bg-sky-800">
              Quelle hinzufügen
            </Link>
          </div>
        )}
      </div>
      <SourceTabs />
      {error && <Alert>{error}</Alert>}
      {notice && <Alert kind="success">{notice} <Link to="/jobs" className="underline">Zum Protokoll</Link></Alert>}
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

const STEPS = ["Art und Adresse", "Zertifikat", "Zugang (Token)", "Prüfen und anlegen"] as const;

function Steps({ step }: { step: number }) {
  return (
    <ol className="grid grid-cols-2 gap-2 sm:grid-cols-4" aria-label="Schritte">
      {STEPS.map((label, i) => (
        <li
          key={label}
          aria-current={i === step ? "step" : undefined}
          className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-sm ${i === step ? "border-sky-500 bg-sky-50 font-medium dark:border-sky-700 dark:bg-sky-950" : i < step ? "border-slate-200 text-slate-600 dark:border-slate-800 dark:text-slate-400" : "border-slate-200 text-slate-500 dark:border-slate-800"}`}
        >
          <span aria-hidden="true" className={`inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full text-xs ${i < step ? "bg-emerald-600 text-white" : i === step ? "bg-sky-700 text-white" : "bg-slate-200 dark:bg-slate-700"}`}>
            {i < step ? "✓" : i + 1}
          </span>
          {label}
        </li>
      ))}
    </ol>
  );
}

function SourceForm({ existing }: { existing: Source | undefined }) {
  // Neue Quellen: Assistent in vier Schritten; vorhandene Quellen: alles auf einer Seite.
  const wizard = !existing;
  const [step, setStep] = useState(0);
  const show = (n: number) => !wizard || step === n;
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

  const runProbe = async (): Promise<boolean> => {
    setError(null);
    setBusy(true);
    try {
      const result = await api.post<Probe>("/discovery/probe", { kind: form.kind, base_url: form.base_url });
      setProbe(result);
      set("base_url", result.base_url);
      setConfirmed(false);
      return true;
    } catch (err) {
      setProbe(null);
      setError(errorMessage(err));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const certificateOk = () => {
    if (isHttp) return true;
    if (form.tls_mode === "pinned") return Boolean(fingerprint) && (!needsProbe || confirmed);
    return probe ? probe.trusted_by_system : !urlChanged;
  };

  /** Weiter im Assistenten – prüft jeweils nur den aktuellen Schritt. */
  const next = async () => {
    setError(null);
    if (step === 0) {
      if (!form.base_url.trim()) {
        setError("Bitte die Adresse eintragen.");
        return;
      }
      if (!form.name.trim()) {
        let host = form.base_url.trim();
        try { host = new URL(host).hostname; } catch { /* Adresse wird beim Speichern geprüft */ }
        set("name", `${SOURCE_KIND_LABEL[form.kind]} ${host}`.slice(0, 100));
      }
      if (isHttp) {
        setStep(2);
        return;
      }
      if (await runProbe()) setStep(1);
      return;
    }
    if (step === 1) {
      if (!certificateOk()) {
        setError(form.tls_mode === "pinned" ? "Bitte den Fingerabdruck vergleichen und bestätigen." : "Das Zertifikat ist für die System-CAs nicht vertrauenswürdig.");
        return;
      }
      setStep(2);
      return;
    }
    if (step === 2) {
      if (!form.token_id.trim() || !form.token_secret.trim()) {
        setError("Bitte Token-ID und Geheimnis eintragen.");
        return;
      }
      setStep(3);
    }
  };
  const back = () => {
    setError(null);
    setStep((s) => (s === 2 && isHttp ? 0 : Math.max(0, s - 1)));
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
        await queryClient.invalidateQueries({ queryKey: ["discovery"] });
        navigate("/discovery");
      } else {
        const created = await api.post<Source>("/discovery/sources", { ...body, kind: form.kind });
        let notice = `Quelle „${created.name}“ angelegt.`;
        if (created.enabled) {
          try {
            await api.post(`/discovery/sources/${created.id}/run`);
            notice += " Die erste Abfrage läuft; neue Funde erscheinen gleich in der Freigabeliste.";
          } catch (err) {
            notice += ` Die erste Abfrage ließ sich nicht starten: ${errorMessage(err)}`;
          }
        }
        await queryClient.invalidateQueries({ queryKey: ["discovery"] });
        navigate("/discovery", { state: { notice } });
      }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      onSubmit={(e) => {
        if (wizard && step < 3) {
          e.preventDefault();
          void next();
          return;
        }
        void submit(e);
      }}
      className="flex flex-col gap-6"
      noValidate
    >
      {wizard && <Steps step={step} />}
      {error && <Alert>{error}</Alert>}
      {show(0) && (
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
          {!wizard && (
            <div className="flex items-end">
              <Button variant="secondary" onClick={() => void runProbe()} disabled={busy || !form.base_url.trim() || isHttp}>
                Zertifikat prüfen
              </Button>
            </div>
          )}
        </div>
        {wizard && (
          <p className="mt-3 text-sm text-slate-600 dark:text-slate-400">
            „Weiter“ verbindet sich mit der Adresse und liest das Zertifikat aus. Der Name ist optional.
          </p>
        )}
      </Card>
      )}

      {(show(1) || (wizard && step === 0 && isHttp)) && (isHttp ? (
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
                Vergleiche den Fingerabdruck mit dem Wert auf dem Server (Oberfläche: Knoten → System → Zertifikate,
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
      ))}

      {show(2) && (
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
        <details className="mt-4 text-sm" open={wizard}>
          <summary className="cursor-pointer font-medium">So legst du das Token an</summary>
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
      )}

      {wizard && step === 3 && (
        <Card title="Zusammenfassung">
          <dl className="divide-y divide-slate-200 dark:divide-slate-800">
            <DetailRow label="Art">{SOURCE_KIND_LABEL[form.kind]}</DetailRow>
            <DetailRow label="Name">{form.name}</DetailRow>
            <DetailRow label="Adresse">{form.base_url}</DetailRow>
            <DetailRow label="Zertifikat">
              {isHttp ? "keins (HTTP)" : form.tls_mode === "pinned" ? <span className="break-all font-mono text-xs">{fingerprint}</span> : "Prüfung über System-CAs"}
            </DetailRow>
            <DetailRow label="Token">{form.token_id}</DetailRow>
          </dl>
        </Card>
      )}

      {show(3) && (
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
      )}

      <div className="flex flex-wrap gap-2">
        {wizard && step > 0 && <Button variant="secondary" onClick={back} disabled={busy}>Zurück</Button>}
        {wizard && step < 3 ? (
          <Button type="submit" disabled={busy}>{busy ? "Verbinde …" : "Weiter"}</Button>
        ) : (
          <Button type="submit" disabled={busy}>{existing ? "Speichern" : "Anlegen und abfragen"}</Button>
        )}
        <Button variant="ghost" onClick={() => navigate("/discovery")}>Abbrechen</Button>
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

function candidateId(c: Candidate): string | null {
  const vmid = c.facts["pve.vmid"];
  if (typeof vmid !== "number" && typeof vmid !== "string") return null;
  const label = c.asset_type === "lxc" ? "CT" : c.asset_type === "vm" ? "VM" : "ID";
  const node = typeof c.facts["pve.node"] === "string" ? ` auf ${c.facts["pve.node"]}` : "";
  return `${label} ${vmid}${node}`;
}

/** Kurzbeschreibung eines Fundes in einer Zeile: ID, Adressen, Quelle. */
function CandidateFacts({ c }: { c: Candidate }) {
  const id = candidateId(c);
  return (
    <p className="text-sm text-slate-600 dark:text-slate-400">
      {[id, c.addresses.join(", ") || null, c.hostname && c.hostname !== c.name ? c.hostname : null, `Quelle: ${c.source_name}`]
        .filter(Boolean)
        .join(" · ")}
      {c.macs.length > 0 && <span className="block font-mono text-xs">{c.macs.join(", ")}</span>}
    </p>
  );
}

export function CandidatesPage() {
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const queryClient = useQueryClient();
  const [view, setView] = useState<"pending" | "ignored">("pending");
  const [linking, setLinking] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string> | null>(null);
  const [message, setMessage] = useState<{ kind: "error" | "success"; text: string } | null>(null);
  const candidates = useQuery({
    queryKey: ["discovery", "candidates", view],
    queryFn: () => api.get<Candidate[]>("/discovery/candidates", { query: { status: view } }),
  });

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["discovery"] });
    await queryClient.invalidateQueries({ queryKey: ["system", "summary"] });
    await queryClient.invalidateQueries({ queryKey: ["assets"] });
  };

  const act = async (action: () => Promise<unknown>, success: string) => {
    setMessage(null);
    try {
      await action();
      setLinking(null);
      setMessage({ kind: "success", text: success });
      await refresh();
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };

  const items = candidates.data ?? [];
  // Eindeutig: kein vorhandenes Asset mit gleicher MAC- oder IP-Adresse – gefahrlos übernehmbar.
  const unique = items.filter((c) => !c.suggested_asset);
  const review = items.filter((c) => c.suggested_asset);
  // Vorauswahl: alle eindeutigen Funde, bis der Benutzer selbst wählt.
  const chosenSet = selected ?? new Set(unique.map((c) => c.id));
  const chosen = unique.filter((c) => chosenSet.has(c.id)).map((c) => c.id);
  const toggle = (id: string) => {
    const next = new Set(chosenSet);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
  };

  const bulk = async (action: "accept" | "ignore", ids: string[]) => {
    if (ids.length === 0) return;
    setMessage(null);
    try {
      const results = await api.post<BulkResult[]>("/discovery/candidates/bulk", { action, ids });
      const ok = results.filter((r) => r.ok).length;
      const failed = results.filter((r) => !r.ok);
      const verb = action === "accept" ? "übernommen" : "ignoriert";
      setSelected(null);
      setMessage(
        failed.length
          ? { kind: "error", text: `${ok} ${verb}, ${failed.length} fehlgeschlagen: ${failed.map((r) => `${r.name ?? r.id}: ${r.error}`).join("; ")}` }
          : { kind: "success", text: `${ok} Fund(e) ${verb}.` },
      );
      await refresh();
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };

  return (
    <>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <h1 className="text-2xl font-semibold tracking-tight">Freigabeliste</h1>
        <div role="tablist" aria-label="Ansicht" className="flex gap-1">
          {(["pending", "ignored"] as const).map((v) => (
            <button
              key={v}
              type="button"
              role="tab"
              aria-selected={view === v}
              onClick={() => { setView(v); setSelected(null); setMessage(null); }}
              className={`rounded-lg px-3 py-2 text-sm ${view === v ? "bg-slate-200 font-medium dark:bg-slate-800" : "hover:bg-slate-100 dark:hover:bg-slate-900"}`}
            >
              {v === "pending" ? "Neue Funde" : "Ignorierte"}
            </button>
          ))}
        </div>
      </div>
      {message && <Alert kind={message.kind}>{message.text}</Alert>}
      {candidates.error && <Alert>{errorMessage(candidates.error)}</Alert>}
      {candidates.data?.length === 0 && (
        <p className="text-sm text-slate-600 dark:text-slate-400">
          {view === "pending" ? "Keine neuen Funde – alles ist übernommen oder zugeordnet." : "Keine ignorierten Funde."}
        </p>
      )}

      {view === "pending" && unique.length > 0 && (
        <Card
          title={`Eindeutige Funde (${unique.length})`}
          actions={
            admin && (
              <div className="flex flex-wrap gap-2">
                <Button
                  onClick={async () => {
                    if (!(await confirmDialog({ title: `${unique.length} eindeutige Funde übernehmen?`, message: "Für jeden Fund wird ein neues Asset angelegt. Keiner davon passt zu einem vorhandenen Asset.", confirmLabel: "Alle übernehmen" }))) return;
                    await bulk("accept", unique.map((c) => c.id));
                  }}
                >
                  Alle eindeutigen übernehmen ({unique.length})
                </Button>
              </div>
            )
          }
        >
          <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
            Diese Funde passen zu keinem vorhandenen Asset und sind vorausgewählt. Soll das künftig ohne Freigabe
            geschehen, schalte in der Quelle „Neue Funde automatisch übernehmen“ ein.
          </p>
          {admin && (
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <Button variant="secondary" size="sm" onClick={() => setSelected(chosen.length === unique.length ? new Set() : new Set(unique.map((c) => c.id)))}>
                {chosen.length === unique.length ? "Auswahl aufheben" : "Alle auswählen"}
              </Button>
              <Button size="sm" disabled={chosen.length === 0} onClick={() => bulk("accept", chosen)}>
                Ausgewählte übernehmen ({chosen.length})
              </Button>
              <Button variant="ghost" size="sm" disabled={chosen.length === 0} onClick={() => bulk("ignore", chosen)}>
                Ausgewählte ignorieren
              </Button>
            </div>
          )}
          <ul className="divide-y divide-slate-200 dark:divide-slate-800">
            {unique.map((c) => (
              <li key={c.id} className="flex items-start gap-3 py-2.5">
                {admin && (
                  <input
                    type="checkbox"
                    className="mt-1 h-4 w-4"
                    aria-label={`${c.name} auswählen`}
                    checked={chosenSet.has(c.id)}
                    onChange={() => toggle(c.id)}
                  />
                )}
                <div className="min-w-0 flex-1">
                  <p className="flex flex-wrap items-center gap-2 font-medium">
                    {c.name}
                    <Badge tone="info">{CANDIDATE_TYPE_LABEL[c.asset_type] ?? c.asset_type}</Badge>
                  </p>
                  <CandidateFacts c={c} />
                  {linking === c.id && (
                    <LinkPicker
                      candidate={c}
                      onDone={(assetId) => act(() => api.post(`/discovery/candidates/${c.id}/link`, { asset_id: assetId }), `„${c.name}“ zugeordnet.`)}
                    />
                  )}
                </div>
                {admin && (
                  <Button variant="ghost" size="sm" onClick={() => setLinking(linking === c.id ? null : c.id)}>
                    Zuordnen …
                  </Button>
                )}
              </li>
            ))}
          </ul>
        </Card>
      )}

      {view === "pending" && review.length > 0 && (
        <Card title={`Bitte prüfen (${review.length})`}>
          <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
            Diese Funde ähneln einem vorhandenen Asset (gleiche MAC- oder IP-Adresse). Meist ist es dasselbe Gerät –
            dann zuordnen, damit kein Doppel entsteht.
          </p>
          <ul className="flex flex-col gap-3">
            {review.map((c) => { const match = c.suggested_asset; return match && (
              <li key={c.id} className="rounded-lg border border-amber-300 bg-amber-50/50 p-3 dark:border-amber-900 dark:bg-amber-950/30">
                <p className="flex flex-wrap items-center gap-2 font-medium">
                  {c.name}
                  <Badge tone="info">{CANDIDATE_TYPE_LABEL[c.asset_type] ?? c.asset_type}</Badge>
                </p>
                <CandidateFacts c={c} />
                <p className="mt-2 text-sm">
                  Passt zu{" "}
                  <Link to={`/assets/${match.id}`} className="font-medium text-sky-700 underline dark:text-sky-400">{match.name}</Link>{" "}
                  ({c.suggestion_reason}).
                </p>
                {admin && (
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Button onClick={() => act(() => api.post(`/discovery/candidates/${c.id}/link`, { asset_id: match.id }), `„${c.name}“ ${match.name} zugeordnet.`)}>
                      {match.name} zuordnen
                    </Button>
                    <Button variant="secondary" onClick={() => act(() => api.post(`/discovery/candidates/${c.id}/accept`), `„${c.name}“ als neues Asset übernommen.`)}>
                      Als neues Asset übernehmen
                    </Button>
                    <Button variant="ghost" onClick={() => setLinking(linking === c.id ? null : c.id)}>Anderem Asset zuordnen</Button>
                    <Button variant="ghost" onClick={() => act(() => api.post(`/discovery/candidates/${c.id}/ignore`), `„${c.name}“ wird ignoriert.`)}>
                      Ignorieren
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
            ); })}
          </ul>
        </Card>
      )}

      {view === "ignored" && items.length > 0 && (
        <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
          {items.map((c) => (
            <li key={c.id} className="flex flex-wrap items-start justify-between gap-2 px-4 py-3">
              <div className="min-w-0">
                <p className="flex flex-wrap items-center gap-2 font-medium">
                  {c.name}
                  <Badge tone="info">{CANDIDATE_TYPE_LABEL[c.asset_type] ?? c.asset_type}</Badge>
                </p>
                <CandidateFacts c={c} />
              </div>
              {admin && (
                <Button variant="secondary" size="sm" onClick={() => act(() => api.post(`/discovery/candidates/${c.id}/restore`), `„${c.name}“ ist wieder in der Freigabeliste.`)}>
                  Wieder anzeigen
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
