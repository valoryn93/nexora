/**
 * Verwaltung › System › Updates: neue Versionen aus GitHub-Releases prüfen und
 * installieren. Die Installation übernimmt ein eigener Root-Dienst auf dem Server;
 * die Oberfläche legt nur den Auftrag ab und zeigt den Fortschritt.
 */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api, errorMessage } from "../api/client";
import Markdown from "../components/Markdown";
import { confirmDialog } from "../components/confirm";
import { Alert, Badge, Button, Card, DetailRow, Field, formatDateTime } from "../components/ui";

export type UpdateRun = {
  state: "running" | "succeeded" | "failed" | string;
  version: string | null;
  from_version: string | null;
  step: string | null;
  message: string | null;
  requested_by: string | null;
  started_at: string | null;
  finished_at: string | null;
};

export type UpdateInfo = {
  current_version: string;
  repository: string;
  token_set: boolean;
  token_set_at: string | null;
  latest: { version: string; notes: string; url: string | null; published_at: string | null; installable: boolean } | null;
  checked_at: string | null;
  check_error: string | null;
  update_available: boolean;
  pending: boolean;
  run: UpdateRun | null;
  log: string[];
};

const RUN_LABEL: Record<string, { text: string; tone: "info" | "good" | "bad" }> = {
  running: { text: "Läuft", tone: "info" },
  succeeded: { text: "Erfolgreich", tone: "good" },
  failed: { text: "Fehlgeschlagen", tone: "bad" },
};

function TokenForm({ info, onSaved }: { info: UpdateInfo; onSaved: () => Promise<void> }) {
  const [token, setToken] = useState("");
  const [message, setMessage] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      await api.put("/system/update/token", { token: token.trim() });
      setToken("");
      setMessage({ kind: "success", text: "Token gespeichert (verschlüsselt)." });
      await onSaved();
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    } finally {
      setBusy(false);
    }
  };

  const remove = async () => {
    const ok = await confirmDialog({
      title: "Token entfernen?",
      message: "Ohne Token kann Nexora ein privates Repository nicht mehr abfragen.",
      confirmLabel: "Entfernen",
      danger: true,
    });
    if (!ok) return;
    try {
      await api.delete("/system/update/token");
      setMessage({ kind: "success", text: "Token entfernt." });
      await onSaved();
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };

  return (
    <div className="mt-4 border-t border-slate-200 pt-4 dark:border-slate-800">
      <h3 className="text-sm font-medium">Zugang zu GitHub</h3>
      <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
        {info.token_set
          ? `Token hinterlegt seit ${formatDateTime(info.token_set_at)}. Er wird nie wieder angezeigt.`
          : "Kein Token hinterlegt. Für ein privates Repository ist einer nötig."}
      </p>
      <form onSubmit={save} className="mt-3 flex flex-wrap items-end gap-2" aria-label="GitHub-Token">
        <div className="min-w-64 flex-1">
          <Field
            label={info.token_set ? "Neuer Token" : "Token"}
            type="password"
            autoComplete="off"
            spellCheck={false}
            value={token}
            onChange={(e) => setToken(e.target.value)}
            hint={`Fine-grained Token nur für ${info.repository}, Berechtigung „Contents: Read-only“`}
          />
        </div>
        <Button type="submit" disabled={busy || token.trim().length < 20}>Speichern</Button>
        {info.token_set && (
          <Button variant="ghost" onClick={remove}>Entfernen</Button>
        )}
      </form>
      {message && <div className="mt-3"><Alert kind={message.kind}>{message.text}</Alert></div>}
    </div>
  );
}

function RunStatus({ run, log }: { run: UpdateRun; log: string[] }) {
  const label = RUN_LABEL[run.state] ?? { text: run.state, tone: "info" as const };
  return (
    <div className="mt-4 rounded-lg border border-slate-200 p-3 dark:border-slate-800" aria-live="polite">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="text-sm font-medium">
          Letztes Update{run.version ? ` auf ${run.version}` : ""}
        </h3>
        <Badge tone={label.tone}>{label.text}</Badge>
        {run.state === "running" && run.step && <span className="text-sm text-slate-600 dark:text-slate-400">{run.step} …</span>}
      </div>
      {run.message && <p className="mt-2 text-sm">{run.message}</p>}
      <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">
        {run.requested_by ? `Angestoßen von ${run.requested_by} · ` : ""}
        gestartet {formatDateTime(run.started_at)}
        {run.finished_at ? ` · beendet ${formatDateTime(run.finished_at)}` : ""}
      </p>
      {log.length > 0 && (
        <details className="mt-2">
          <summary className="cursor-pointer text-sm text-sky-700 dark:text-sky-400">Protokoll anzeigen</summary>
          <pre className="mt-2 max-h-72 overflow-auto rounded bg-slate-100 p-2 text-xs dark:bg-slate-900">{log.join("\n")}</pre>
        </details>
      )}
    </div>
  );
}

export default function UpdateCard() {
  const queryClient = useQueryClient();
  const [checking, setChecking] = useState(false);
  const [notice, setNotice] = useState<{ kind: "success" | "error" | "info"; text: string } | null>(null);
  const query = useQuery({
    queryKey: ["system", "update"],
    queryFn: () => api.get<UpdateInfo>("/system/update"),
    // Während eines Updates oder einer Prüfung eng nachfragen
    refetchInterval: (q) => {
      const data = q.state.data;
      const busy = checking || data?.pending || data?.run?.state === "running";
      return busy || q.state.error ? 3_000 : 60_000;
    },
    retry: false,
  });
  const info = query.data;
  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["system", "update"] });
    await queryClient.invalidateQueries({ queryKey: ["system", "summary"] });
  };

  const check = async () => {
    setNotice(null);
    setChecking(true);
    const before = info?.checked_at ?? null;
    try {
      await api.post("/system/update/check", {});
      // Auf das Ergebnis des Prüf-Jobs warten (höchstens ~30 s)
      for (let i = 0; i < 15; i++) {
        await new Promise((r) => setTimeout(r, 2_000));
        const next = await api.get<UpdateInfo>("/system/update");
        queryClient.setQueryData(["system", "update"], next);
        if (next.checked_at !== before) {
          setNotice(
            next.check_error
              ? { kind: "error", text: next.check_error }
              : next.update_available
                ? { kind: "info", text: `Version ${next.latest?.version} ist verfügbar.` }
                : { kind: "success", text: "Nexora ist auf dem neuesten Stand." },
          );
          await refresh();
          return;
        }
      }
      setNotice({ kind: "info", text: "Die Prüfung läuft noch – das Ergebnis erscheint hier, sobald es da ist." });
    } catch (err) {
      setNotice({ kind: "error", text: errorMessage(err) });
    } finally {
      setChecking(false);
    }
  };

  const install = async () => {
    if (!info?.latest) return;
    const ok = await confirmDialog({
      title: `Update auf ${info.latest.version} installieren?`,
      message: "Nexora ist währenddessen einige Minuten nicht erreichbar.",
      details: [
        "Vorher werden Datenbank und Konfiguration gesichert.",
        "Das Paket wird von GitHub geladen und über Prüfsummen kontrolliert.",
        "Schlägt etwas fehl, wird die bisherige Version samt Daten wiederhergestellt.",
      ],
      confirmLabel: "Jetzt installieren",
    });
    if (!ok) return;
    setNotice(null);
    try {
      const next = await api.post<UpdateInfo>("/system/update/install", { version: info.latest.version });
      queryClient.setQueryData(["system", "update"], next);
    } catch (err) {
      setNotice({ kind: "error", text: errorMessage(err) });
    }
  };

  if (query.isPending) return null;
  // Während des Updates startet die API neu – dann kurz keine Antwort
  const restarting = !!query.error && !!info;
  if (!info) return query.error ? <Alert>{errorMessage(query.error)}</Alert> : null;

  const running = info.pending || info.run?.state === "running";
  const latest = info.latest;
  const newVersionActive = info.current_version !== __APP_VERSION__;

  return (
    <Card
      title="Updates"
      actions={
        <Button variant="ghost" onClick={check} disabled={checking || running}>
          {checking ? "Prüfe …" : "Jetzt prüfen"}
        </Button>
      }
    >
      {restarting && running && (
        <div className="mb-3"><Alert kind="info">Nexora startet gerade neu – die Seite verbindet sich gleich wieder.</Alert></div>
      )}
      {newVersionActive && (
        <div className="mb-3">
          <Alert kind="success">
            Nexora {info.current_version} ist aktiv.{" "}
            <button type="button" className="underline" onClick={() => window.location.reload()}>Seite neu laden</button>
          </Alert>
        </div>
      )}
      <dl className="divide-y divide-slate-200 dark:divide-slate-800">
        <DetailRow label="Installiert">{info.current_version}</DetailRow>
        <DetailRow label="Neueste Version">
          {latest ? (
            <span className="inline-flex flex-wrap items-center gap-2">
              {latest.url ? <a href={latest.url} target="_blank" rel="noreferrer noopener" className="text-sky-700 underline dark:text-sky-400">{latest.version}</a> : latest.version}
              {latest.published_at && <span className="text-xs text-slate-600 dark:text-slate-400">vom {formatDateTime(latest.published_at)}</span>}
              {info.update_available ? <Badge tone="info">Neu</Badge> : <Badge tone="good">Aktuell</Badge>}
            </span>
          ) : "noch nicht geprüft"}
        </DetailRow>
        <DetailRow label="Zuletzt geprüft">{formatDateTime(info.checked_at)} <span className="text-xs text-slate-600 dark:text-slate-400">(automatisch täglich)</span></DetailRow>
        <DetailRow label="Quelle"><span className="font-mono text-xs">github.com/{info.repository}</span></DetailRow>
      </dl>
      {info.check_error && <div className="mt-3"><Alert>Letzte Prüfung: {info.check_error}</Alert></div>}
      {notice && <div className="mt-3"><Alert kind={notice.kind}>{notice.text}</Alert></div>}

      {info.update_available && latest && (
        <div className="mt-4 flex flex-col gap-3">
          {latest.installable ? (
            <div>
              <Button onClick={install} disabled={running}>
                {running ? "Update läuft …" : `Update auf ${latest.version} installieren`}
              </Button>
            </div>
          ) : (
            <Alert kind="info">Das Installationspaket für {latest.version} wird auf GitHub noch gebaut. Prüfe in ein paar Minuten erneut.</Alert>
          )}
          {latest.notes.trim() && (
            <details>
              <summary className="cursor-pointer text-sm text-sky-700 dark:text-sky-400">Was ist neu in {latest.version}?</summary>
              <div className="mt-2 text-sm"><Markdown text={latest.notes} /></div>
            </details>
          )}
        </div>
      )}
      {info.pending && (
        <div className="mt-3"><Alert kind="info">Update-Auftrag abgelegt – der Updater startet gleich.</Alert></div>
      )}
      {info.run && <RunStatus run={info.run} log={info.log} />}
      <TokenForm info={info} onSaved={refresh} />
    </Card>
  );
}
