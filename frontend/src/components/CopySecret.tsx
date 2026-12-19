/** Geheimnis abrufen: in die Zwischenablage kopieren oder kurz im Klartext anzeigen (nur mit dem
 *  Recht „Passwörter abrufen“). Jeder Abruf steht serverseitig im Audit-Log, auch das Anzeigen.
 *  Ein angezeigter Wert verschwindet nach 30 Sekunden, beim Verlassen der Seite und auf Knopfdruck. */
import { useEffect, useRef, useState } from "react";
import { api, errorMessage } from "../api/client";
import { Button } from "./ui";

const SHOW_SECONDS = 30;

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
  const [shown, setShown] = useState<string | null>(null);
  const timer = useRef<number | null>(null);

  const hide = () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    setShown(null);
  };
  useEffect(() => () => { if (timer.current !== null) window.clearTimeout(timer.current); }, []);

  const fetchValue = async () => {
    const result = await api.post<Record<string, string>>(path);
    return result[field] ?? "";
  };
  const copy = async () => {
    setMessage(null);
    try {
      await navigator.clipboard.writeText(await fetchValue());
      setState("copied");
      window.setTimeout(() => setState("idle"), 3000);
    } catch (err) {
      setMessage(errorMessage(err));
    }
  };
  const show = async () => {
    setMessage(null);
    try {
      const value = await fetchValue();
      if (timer.current !== null) window.clearTimeout(timer.current);
      setShown(value);
      timer.current = window.setTimeout(hide, SHOW_SECONDS * 1000);
    } catch (err) {
      setMessage(errorMessage(err));
    }
  };
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <Button variant="secondary" size="sm" onClick={copy} aria-label={`${label} kopieren`}>
        {state === "copied" ? "Kopiert ✓" : buttonText}
      </Button>
      {shown === null ? (
        <Button variant="secondary" size="sm" onClick={show} aria-label={`${label} anzeigen`}>
          Anzeigen
        </Button>
      ) : (
        <>
          <Button variant="secondary" size="sm" onClick={hide} aria-label={`${label} verbergen`}>
            Verbergen
          </Button>
          <code
            aria-label={`${label} im Klartext`}
            className="select-all break-all rounded bg-amber-100 px-1.5 py-0.5 font-mono text-sm dark:bg-amber-950"
          >
            {shown === "" ? "(leer)" : shown}
          </code>
          <span className="text-xs text-slate-500 dark:text-slate-400">wird nach {SHOW_SECONDS} s ausgeblendet</span>
        </>
      )}
      {message && <span className="text-xs text-red-700 dark:text-red-300">{message}</span>}
    </span>
  );
}
