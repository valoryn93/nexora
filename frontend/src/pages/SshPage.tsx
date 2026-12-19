/** SSH-Discovery: Schlüssel, Setup-Skript, Ziele mit Mehrfachauswahl, Hostkeys. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";
import { api, errorMessage } from "../api/client";
import { ASSET_TYPE_LABEL } from "../api/inventory";
import { SSH_STATUS_LABEL, setupCommand, sshTone, type Identity, type Setup, type SshSettings, type Target } from "../api/ssh";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, DetailRow, Field, formatDateTime } from "../components/ui";
import { confirmDialog } from "../components/confirm";

function download(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text], { type: "text/x-shellscript" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

function IdentityCard({ admin, onError }: { admin: boolean; onError: (m: string | null) => void }) {
  const queryClient = useQueryClient();
  const identity = useQuery({ queryKey: ["ssh", "identity"], queryFn: () => api.get<Identity | null>("/ssh/identity") });
  const create = async (rotate: boolean) => {
    if (rotate && !(await confirmDialog({ title: "Schlüssel wechseln?", message: "Danach muss das Setup-Skript auf allen Zielen erneut ausgeführt werden.", confirmLabel: "Schlüssel wechseln", danger: true }))) return;
    onError(null);
    try {
      await api.post("/ssh/identity", { rotate });
      await queryClient.invalidateQueries({ queryKey: ["ssh"] });
    } catch (err) {
      onError(errorMessage(err));
    }
  };
  const id = identity.data;
  return (
    <Card title="Schlüssel von Nexora">
      {id === null && (
        <div className="flex flex-col gap-3 text-sm">
          <p>Nexora meldet sich mit einem eigenen Ed25519-Schlüssel als Konto nexora-ro an. Der private Teil wird verschlüsselt gespeichert.</p>
          {admin && <div><Button onClick={() => create(false)}>Schlüssel erzeugen</Button></div>}
        </div>
      )}
      {id && (
        <>
          <dl className="divide-y divide-slate-200 dark:divide-slate-800">
            <DetailRow label="Fingerabdruck"><span className="break-all font-mono text-xs">{id.fingerprint}</span></DetailRow>
            <DetailRow label="Erzeugt">{formatDateTime(id.created_at)}</DetailRow>
            <DetailRow label="Öffentlicher Schlüssel"><code className="block break-all font-mono text-xs select-all">{id.public_key}</code></DetailRow>
          </dl>
          {admin && <div className="mt-3"><Button variant="secondary" onClick={() => create(true)}>Schlüssel wechseln</Button></div>}
        </>
      )}
    </Card>
  );
}

function SetupCard() {
  const [source, setSource] = useState("");
  const [query, setQuery] = useState<string | null>(null);
  const setup = useQuery({
    queryKey: ["ssh", "setup", query],
    queryFn: () => api.get<Setup>("/ssh/setup", { query: { source: query ?? undefined } }),
  });
  const s = setup.data;
  const command = s ? setupCommand(window.location.origin, s) : null;
  const [copied, setCopied] = useState(false);
  const copyCommand = async () => {
    if (!command) return;
    await navigator.clipboard?.writeText(command);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 3000);
  };
  return (
    <Card title="Setup-Skript für Zielsysteme">
      <div className="flex flex-col gap-3 text-sm">
        <p>
          Auf jedem Zielsystem einmal den Befehl unten als root ausführen. Das Skript fragt vorher nach (Ja/Nein), installiert
          sudo, falls es fehlt, legt das Konto nexora-ro an (Anmeldung nur mit dem Schlüssel von Nexora und nur von der
          angegebenen Adresse), installiert den nur lesenden nexora-helper und erlaubt per sudo ausschließlich
          <code> nexora-helper inventory</code>.
        </p>
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setQuery(source.trim() || null);
          }}
        >
          <Field
            label="Adresse von Nexora"
            hint={s?.default_source ? `Vom Installer: ${s.default_source}. Auch ein Netz ist möglich.` : "IP-Adresse oder Netz, von dem Nexora zugreift."}
            value={source}
            onChange={(e) => setSource(e.target.value)}
          />
          <Button type="submit" variant="secondary">Übernehmen</Button>
        </form>
        {setup.error && <Alert>{errorMessage(setup.error)}</Alert>}
        {s && !s.script && <Alert kind="info">Zuerst den Schlüssel erzeugen und die Adresse von Nexora angeben.</Alert>}
        {s?.script && (
          <>
            <p>Gilt für Zugriffe von <span className="font-mono">{s.source}</span>.</p>
            {command && (
              <div className="flex flex-col gap-2">
                <p className="font-medium">Befehl für das Zielsystem (als root)</p>
                <pre
                  aria-label="Befehl für das Zielsystem"
                  className="overflow-x-auto whitespace-pre-wrap break-all rounded bg-slate-100 p-2 font-mono text-xs select-all dark:bg-slate-900"
                >{command}</pre>
                <div className="flex flex-wrap items-center gap-2">
                  <Button onClick={copyCommand}>{copied ? "Kopiert ✓" : "Befehl kopieren"}</Button>
                  <span className="text-xs text-slate-600 dark:text-slate-400">
                    Braucht curl auf dem Zielsystem (apt-get install curl). Der Befehl prüft das Skript vor dem Start
                    mit dem SHA-256-Wert; das Zertifikat von Nexora wird nicht geprüft (<code>curl -k</code>). Zum
                    Entfernen das Skript herunterladen und mit <code>--remove</code> ausführen.
                  </span>
                </div>
              </div>
            )}
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => download("nexora-setup.sh", s.script ?? "")}>Skript herunterladen</Button>
              <Button variant="secondary" onClick={() => void navigator.clipboard?.writeText(s.script ?? "")}>In Zwischenablage kopieren</Button>
            </div>
            <details>
              <summary className="cursor-pointer font-medium">Skript anzeigen</summary>
              <pre className="mt-2 max-h-96 overflow-auto rounded bg-slate-100 p-2 font-mono text-xs dark:bg-slate-900">{s.script}</pre>
            </details>
          </>
        )}
      </div>
    </Card>
  );
}

function IntervalCard({ admin }: { admin: boolean }) {
  const queryClient = useQueryClient();
  const settings = useQuery({ queryKey: ["ssh", "settings"], queryFn: () => api.get<SshSettings>("/ssh/settings") });
  const [value, setValue] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const current = settings.data;
  if (!current) return null;
  return (
    <Card title="Zeitplan">
      {error && <div className="mb-2"><Alert>{error}</Alert></div>}
      <form
        className="flex flex-wrap items-end gap-2"
        onSubmit={async (e) => {
          e.preventDefault();
          setError(null);
          try {
            await api.patch("/ssh/settings", { interval_minutes: Number(value ?? current.interval_minutes) });
            setValue(null);
            await queryClient.invalidateQueries({ queryKey: ["ssh", "settings"] });
          } catch (err) {
            setError(errorMessage(err));
          }
        }}
      >
        <Field
          label="Alle Ziele abfragen, Intervall in Minuten"
          type="number"
          min={0}
          max={10080}
          disabled={!admin}
          value={value ?? String(current.interval_minutes)}
          onChange={(e) => setValue(e.target.value)}
          hint="15 bis 10080 Minuten; 0 = nur manuell."
        />
        {admin && <Button type="submit" variant="secondary">Speichern</Button>}
      </form>
    </Card>
  );
}

export default function SshPage() {
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [message, setMessage] = useState<{ kind: "error" | "success"; text: string } | null>(null);
  const [filter, setFilter] = useState<"all" | "enabled" | "hostkey">("all");
  const targets = useQuery({ queryKey: ["ssh", "targets"], queryFn: () => api.get<Target[]>("/ssh/targets"), refetchInterval: 15_000 });

  const all = targets.data ?? [];
  const items = all.filter((t) =>
    filter === "enabled" ? t.enabled : filter === "hostkey" ? t.pending_fingerprint !== null : true,
  );
  const chosen = items.filter((t) => selected.has(t.asset.id));
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const act = async (action: () => Promise<string>) => {
    setMessage(null);
    try {
      const text = await action();
      setMessage({ kind: "success", text });
      setSelected(new Set());
      await queryClient.invalidateQueries({ queryKey: ["ssh"] });
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };

  const enable = (enabled: boolean) =>
    act(async () => {
      await api.post("/ssh/targets/enable", { asset_ids: chosen.map((t) => t.asset.id), enabled });
      return `${chosen.length} Ziel(e) ${enabled ? "eingeschaltet" : "ausgeschaltet"}.`;
    });

  const confirmKeys = async () => {
    const pending = chosen.filter((t) => t.pending_fingerprint);
    if (pending.length === 0) return;
    const list = pending.map((t) => `${t.asset.name}: ${t.pending_fingerprint}`);
    if (!(await confirmDialog({ title: "Diese Hostkeys bestätigen?", message: "Bitte vorher mit den Systemen vergleichen.", details: list, confirmLabel: "Bestätigen" }))) return;
    void act(async () => {
      const results = await api.post<{ asset_id: string; ok: boolean; error: string | null }[]>("/ssh/hostkeys/confirm", {
        items: pending.map((t) => ({ asset_id: t.asset.id, fingerprint: t.pending_fingerprint })),
      });
      const failed = results.filter((r) => !r.ok);
      if (failed.length) throw new Error(failed.map((r) => r.error).join("; "));
      return `${results.length} Hostkey(s) bestätigt.`;
    });
  };

  const runSelected = () =>
    act(async () => {
      let started = 0;
      for (const t of chosen.filter((x) => x.enabled)) {
        try {
          await api.post(`/ssh/targets/${t.asset.id}/run`);
          started += 1;
        } catch {
          // läuft bereits: ignorieren
        }
      }
      return `${started} Abfrage(n) gestartet.`;
    });

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">SSH</h1>
      {message && <Alert kind={message.kind}>{message.text}</Alert>}
      <IdentityCard admin={admin} onError={(m) => setMessage(m ? { kind: "error", text: m } : null)} />
      {admin && <SetupCard />}
      <IntervalCard admin={admin} />
      <Card
        title="Ziele"
        actions={
          <div className="flex flex-wrap gap-1 text-sm" role="group" aria-label="Filter">
            {(["all", "enabled", "hostkey"] as const).map((f) => (
              <button
                key={f}
                type="button"
                aria-pressed={filter === f}
                onClick={() => setFilter(f)}
                className={`rounded-lg px-3 py-1.5 ${filter === f ? "bg-slate-200 font-medium dark:bg-slate-800" : "hover:bg-slate-100 dark:hover:bg-slate-900"}`}
              >
                {{ all: "Alle", enabled: "Eingeschaltet", hostkey: "Hostkey offen" }[f]}
              </button>
            ))}
          </div>
        }
      >
        {targets.error && <Alert>{errorMessage(targets.error)}</Alert>}
        {admin && items.length > 0 && (
          <div className="mb-3 flex flex-wrap gap-2">
            <Button variant="secondary" onClick={() => setSelected(chosen.length === items.length ? new Set() : new Set(items.map((t) => t.asset.id)))}>
              {chosen.length === items.length ? "Auswahl aufheben" : "Alle auswählen"}
            </Button>
            <Button disabled={!chosen.length} onClick={() => enable(true)}>Einschalten ({chosen.length})</Button>
            <Button variant="ghost" disabled={!chosen.length} onClick={() => enable(false)}>Ausschalten</Button>
            <Button variant="secondary" disabled={!chosen.some((t) => t.pending_fingerprint)} onClick={confirmKeys}>Hostkeys bestätigen</Button>
            <Button variant="secondary" disabled={!chosen.some((t) => t.enabled)} onClick={runSelected}>Abfragen</Button>
            <Button
              variant="secondary"
              onClick={() =>
                act(async () => {
                  const { enqueued } = await api.post<{ enqueued: number }>("/ssh/run-all");
                  return `${enqueued} Abfrage(n) eingereiht.`;
                })
              }
            >
              Alle eingeschalteten abfragen
            </Button>
          </div>
        )}
        {items.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">Keine passenden Assets.</p>}
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {items.map((t) => (
            <li key={t.asset.id} className="flex flex-col gap-1 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-3">
                  {admin && (
                    <input type="checkbox" className="h-5 w-5" aria-label={`${t.asset.name} auswählen`} checked={selected.has(t.asset.id)} onChange={() => toggle(t.asset.id)} />
                  )}
                  <Link to={`/assets/${t.asset.id}`} className="font-medium text-sky-700 underline dark:text-sky-400">{t.asset.name}</Link>
                  <span className="text-xs text-slate-600 dark:text-slate-400">{ASSET_TYPE_LABEL[t.asset.asset_type]}</span>
                </div>
                <div className="flex flex-wrap gap-1">
                  {!t.enabled ? <Badge>Aus</Badge> : <Badge tone={sshTone(t.last_status)}>{t.last_status ? SSH_STATUS_LABEL[t.last_status] : "Noch nicht abgefragt"}</Badge>}
                </div>
              </div>
              <p className="text-sm text-slate-600 dark:text-slate-400">
                {t.effective_address ? `${t.username}@${t.effective_address}:${t.port}` : "keine Adresse (primäre IP fehlt)"}
                {t.last_run_at && ` · ${formatDateTime(t.last_run_at)}`}
              </p>
              {t.pending_fingerprint && (
                <p className="text-sm">Hostkey zur Bestätigung: <span className="break-all font-mono text-xs">{t.pending_fingerprint}</span></p>
              )}
              {t.enabled && t.last_message && t.last_status !== "succeeded" && <p className="text-sm">{t.last_message}</p>}
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}
