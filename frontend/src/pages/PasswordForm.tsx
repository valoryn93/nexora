import { useState, type FormEvent } from "react";
import { api, errorMessage } from "../api/client";
import { Alert, Button, Field } from "../components/ui";

export const PASSWORD_HINT =
  "Mindestens 12 Zeichen. Lange Passphrasen sind ideal, Sonderzeichen sind nicht vorgeschrieben.";

/** Formular zum Ändern des eigenen Passworts. */
export default function PasswordForm({ onDone }: { onDone: () => void | Promise<void> }) {
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (next !== repeat) {
      setError("Die beiden neuen Passwörter stimmen nicht überein.");
      return;
    }
    setBusy(true);
    try {
      await api.post("/auth/password", { current_password: current, new_password: next });
      setCurrent("");
      setNext("");
      setRepeat("");
      await onDone();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex max-w-md flex-col gap-4" aria-label="Passwort ändern">
      {error && <Alert>{error}</Alert>}
      <Field
        label="Aktuelles Passwort"
        type="password"
        autoComplete="current-password"
        required
        value={current}
        onChange={(e) => setCurrent(e.target.value)}
      />
      <Field
        label="Neues Passwort"
        type="password"
        autoComplete="new-password"
        required
        minLength={12}
        maxLength={128}
        value={next}
        onChange={(e) => setNext(e.target.value)}
        hint={PASSWORD_HINT}
      />
      <Field
        label="Neues Passwort wiederholen"
        type="password"
        autoComplete="new-password"
        required
        value={repeat}
        onChange={(e) => setRepeat(e.target.value)}
      />
      <Button type="submit" disabled={busy}>
        {busy ? "Speichern …" : "Passwort ändern"}
      </Button>
    </form>
  );
}
