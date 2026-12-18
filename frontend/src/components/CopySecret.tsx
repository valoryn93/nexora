/** Geheimnis abrufen und in die Zwischenablage legen (nur mit dem Recht „Passwörter abrufen“).
 *  Der Wert wird nie angezeigt; jeder Abruf steht serverseitig im Audit-Log. */
import { useState } from "react";
import { api, errorMessage } from "../api/client";
import { Button } from "./ui";

export default function CopySecret({
  path,
  field,
  label,
  buttonText = "Kopieren",
}: {
  path: string;
  field: string;
  label: string;
  buttonText?: string;
}) {
  const [state, setState] = useState<"idle" | "copied">("idle");
  const [message, setMessage] = useState<string | null>(null);
  const copy = async () => {
    setMessage(null);
    try {
      const result = await api.post<Record<string, string>>(path);
      await navigator.clipboard.writeText(result[field] ?? "");
      setState("copied");
      window.setTimeout(() => setState("idle"), 3000);
    } catch (err) {
      setMessage(errorMessage(err));
    }
  };
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button variant="secondary" size="sm" onClick={copy} aria-label={`${label} kopieren`}>
        {state === "copied" ? "Kopiert ✓" : buttonText}
      </Button>
      {message && <span className="text-xs text-red-700 dark:text-red-300">{message}</span>}
    </span>
  );
}
