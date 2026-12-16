import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useNavigate } from "react-router";
import { api, errorMessage } from "../api/client";
import type { RecoveryCodes, SessionInfo, TotpSetup } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Alert, Button, Card, Field, formatDateTime } from "../components/ui";
import PasswordForm from "./PasswordForm";

function RecoveryCodeList({ codes }: { codes: string[] }) {
  return (
    <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 dark:border-amber-800 dark:bg-amber-950">
      <p className="mb-2 text-sm font-medium text-amber-900 dark:text-amber-100">
        Wiederherstellungscodes – jetzt sicher aufbewahren (z. B. im Passwortmanager). Sie werden
        nur einmal angezeigt; jeder Code funktioniert einmal.
      </p>
      <ul className="grid grid-cols-2 gap-1 font-mono text-sm select-all">
        {codes.map((c) => (
          <li key={c}>{c}</li>
        ))}
      </ul>
    </div>
  );
}

function TotpSection() {
  const { me, refresh } = useAuth();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [setup, setSetup] = useState<TotpSetup | null>(null);
  const [codes, setCodes] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [mode, setMode] = useState<"idle" | "disable" | "regenerate">("idle");

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const start = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      setSetup(await api.post<TotpSetup>("/auth/totp/setup", { password }));
      setPassword("");
    });
  };

  const confirm = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const result = await api.post<RecoveryCodes>("/auth/totp/confirm", { code });
      setCodes(result.recovery_codes);
      setSetup(null);
      setCode("");
      await refresh();
    });
  };

  const protectedAction = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      if (mode === "disable") {
        await api.post("/auth/totp/disable", { password, code });
        await refresh();
      } else {
        const result = await api.post<RecoveryCodes>("/auth/totp/recovery-codes", {
          password,
          code,
        });
        setCodes(result.recovery_codes);
      }
      setPassword("");
      setCode("");
      setMode("idle");
    });
  };

  return (
    <Card title="Zwei-Faktor-Anmeldung">
      <div className="flex max-w-md flex-col gap-4">
        {error && <Alert>{error}</Alert>}
        {codes && <RecoveryCodeList codes={codes} />}

        {!me?.totp_enabled && !setup && (
          <form onSubmit={start} className="flex flex-col gap-4" aria-label="TOTP einrichten">
            <p className="text-sm text-slate-600 dark:text-slate-400">
              Schützt das Konto zusätzlich mit einem Code aus einer Authenticator-App (z. B.
              Aegis, 2FAS, Google Authenticator).
            </p>
            <Field
              label="Passwort zur Bestätigung"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <Button type="submit" disabled={busy}>
              Einrichtung starten
            </Button>
          </form>
        )}

        {setup && (
          <form onSubmit={confirm} className="flex flex-col gap-4" aria-label="TOTP bestätigen">
            <p className="text-sm">QR-Code mit der Authenticator-App scannen:</p>
            <img
              src={setup.qr_data_uri}
              alt="QR-Code für die Authenticator-App"
              className="h-48 w-48 rounded bg-white p-1"
            />
            <p className="text-sm">
              Oder Schlüssel manuell eingeben:{" "}
              <code className="font-mono break-all select-all">{setup.secret}</code>
            </p>
            <Field
              label="Angezeigter Code"
              inputMode="numeric"
              autoComplete="one-time-code"
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
            <Button type="submit" disabled={busy}>
              Aktivieren
            </Button>
          </form>
        )}

        {me?.totp_enabled && mode === "idle" && (
          <div className="flex flex-col gap-3">
            <Alert kind="success">Die Zwei-Faktor-Anmeldung ist aktiv.</Alert>
            <div className="flex flex-wrap gap-2">
              <Button variant="secondary" onClick={() => setMode("regenerate")}>
                Neue Wiederherstellungscodes
              </Button>
              <Button variant="danger" onClick={() => setMode("disable")}>
                Deaktivieren
              </Button>
            </div>
          </div>
        )}

        {me?.totp_enabled && mode !== "idle" && (
          <form
            onSubmit={protectedAction}
            className="flex flex-col gap-4"
            aria-label={mode === "disable" ? "TOTP deaktivieren" : "Codes erneuern"}
          >
            <Field
              label="Passwort"
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <Field
              label="Code aus der App oder Wiederherstellungscode"
              autoComplete="one-time-code"
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
            <div className="flex flex-wrap gap-2">
              <Button type="submit" variant={mode === "disable" ? "danger" : "primary"} disabled={busy}>
                {mode === "disable" ? "Deaktivieren" : "Codes erzeugen"}
              </Button>
              <Button variant="secondary" onClick={() => setMode("idle")}>
                Abbrechen
              </Button>
            </div>
          </form>
        )}
      </div>
    </Card>
  );
}

function SessionsSection() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { logout } = useAuth();
  const sessions = useQuery({
    queryKey: ["auth", "sessions"],
    queryFn: () => api.get<SessionInfo[]>("/auth/sessions"),
  });
  const revoke = useMutation({
    // Die eigene, aktuelle Sitzung wird über die Abmeldung beendet: Server-Sitzung
    // löschen, Cookies entfernen, lokalen Zustand leeren und zur Anmeldung wechseln.
    mutationFn: async (session: SessionInfo) => {
      if (session.current) {
        await logout();
      } else {
        await api.delete(`/auth/sessions/${session.id}`);
      }
    },
    onSuccess: async (_, session) => {
      if (session.current) {
        navigate("/login", { replace: true });
      } else {
        await queryClient.invalidateQueries({ queryKey: ["auth", "sessions"] });
      }
    },
  });

  return (
    <Card title="Angemeldete Sitzungen">
      {sessions.error && <Alert>{errorMessage(sessions.error)}</Alert>}
      {revoke.error && <Alert>{errorMessage(revoke.error)}</Alert>}
      <ul className="divide-y divide-slate-200 dark:divide-slate-800">
        {sessions.data?.map((s) => (
          <li key={s.id} className="flex flex-wrap items-center justify-between gap-2 py-3">
            <div className="text-sm">
              <p className="font-medium">
                {s.ip ?? "unbekannte Adresse"} {s.current && "(diese Sitzung)"}
              </p>
              <p className="text-slate-600 dark:text-slate-400">
                Aktiv: {formatDateTime(s.last_seen_at)} · Angemeldet: {formatDateTime(s.created_at)}
              </p>
              <p className="max-w-md truncate text-xs text-slate-500">{s.user_agent}</p>
            </div>
            <Button
              variant="secondary"
              onClick={() => revoke.mutate(s)}
              disabled={revoke.isPending}
              aria-label={s.current ? "Diese Sitzung beenden und abmelden" : `Sitzung ${s.ip ?? ""} beenden`}
            >
              {s.current ? "Beenden und abmelden" : "Beenden"}
            </Button>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export default function AccountPage() {
  const { me, refresh } = useAuth();
  const [changed, setChanged] = useState(false);
  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Mein Konto</h1>
      <p className="text-sm text-slate-600 dark:text-slate-400">
        Angemeldet als <strong>{me?.username}</strong>
      </p>
      <Card title="Passwort ändern">
        {changed && (
          <div className="mb-4">
            <Alert kind="success">Passwort geändert. Andere Sitzungen wurden beendet.</Alert>
          </div>
        )}
        <PasswordForm
          onDone={async () => {
            setChanged(true);
            await refresh();
          }}
        />
      </Card>
      <TotpSection />
      <SessionsSection />
    </>
  );
}
