import { LogoMark } from "../components/Logo";
import { useRef, useState, type FormEvent } from "react";
import { Navigate } from "react-router";
import { api, errorMessage } from "../api/client";
import type { LoginResponse, MfaResponse } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { ThemeToggle } from "../components/Layout";
import { Alert, Button, Field } from "../components/ui";

type Step = "password" | "totp";

export default function LoginPage() {
  const { me, setMe } = useAuth();
  // Hinweis, der nach der Anmeldung auf der Startseite erscheinen soll.
  const pendingNotice = useRef<string | undefined>(undefined);
  const [step, setStep] = useState<Step>("password");
  const [useRecovery, setUseRecovery] = useState(false);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (me) {
    const notice = pendingNotice.current;
    return (
      <Navigate
        to={me.must_change_password ? "/passwort-aendern" : "/"}
        replace
        state={notice ? { notice } : undefined}
      />
    );
  }

  const submitPassword = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await api.post<LoginResponse>("/auth/login", { username, password });
      setPassword("");
      if (result.status === "totp_required") {
        setStep("totp");
      } else if (result.user) {
        setMe(result.user);
      }
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const submitCode = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const result = await api.post<MfaResponse>(
        "/auth/login/totp",
        useRecovery ? { recovery_code: code } : { code },
      );
      const remaining = result.remaining_recovery_codes;
      if (remaining !== null) {
        pendingNotice.current = `Wiederherstellungscode verwendet – noch ${remaining} übrig. Neue Codes unter „Mein Konto“.`;
      }
      setMe(result.user);
    } catch (err) {
      setCode("");
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto flex min-h-screen max-w-sm flex-col justify-center gap-6 px-4 py-10">
      <div className="flex items-center justify-between">
        <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight">
          <LogoMark className="h-9 w-9" title="" />
          Nexora
        </h1>
        <ThemeToggle />
      </div>
      {error && <Alert>{error}</Alert>}

      {step === "password" ? (
        <form onSubmit={submitPassword} className="flex flex-col gap-4" aria-label="Anmeldung">
          <Field
            label="Benutzername"
            autoComplete="username"
            autoCapitalize="none"
            required
            value={username}
            onChange={(e) => setUsername(e.target.value)}
          />
          <Field
            label="Passwort"
            type="password"
            autoComplete="current-password"
            required
            value={password}
            onChange={(e) => setPassword(e.target.value)}
          />
          <Button type="submit" disabled={busy}>
            {busy ? "Anmelden …" : "Anmelden"}
          </Button>
        </form>
      ) : (
        <form onSubmit={submitCode} className="flex flex-col gap-4" aria-label="Zweiter Faktor">
          {useRecovery ? (
            <Field
              label="Wiederherstellungscode"
              autoComplete="off"
              autoCapitalize="none"
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
              hint="Format: xxxx-xxxx-xxxx. Jeder Code funktioniert nur einmal."
            />
          ) : (
            <Field
              label="Code aus der Authenticator-App"
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="[0-9 ]{6,7}"
              required
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
          )}
          <Button type="submit" disabled={busy}>
            {busy ? "Prüfen …" : "Bestätigen"}
          </Button>
          <Button
            variant="ghost"
            onClick={() => {
              setUseRecovery(!useRecovery);
              setCode("");
              setError(null);
            }}
          >
            {useRecovery ? "Code aus der App verwenden" : "Wiederherstellungscode verwenden"}
          </Button>
        </form>
      )}
    </div>
  );
}
