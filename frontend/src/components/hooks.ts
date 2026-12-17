import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, errorMessage } from "../api/client";

/** Wert erst nach einer Tipppause übernehmen (Sofortsuche ohne Knopf). */
export function useDebounced<T>(value: T, delay = 300): T {
  const [current, setCurrent] = useState(value);
  useEffect(() => {
    const id = window.setTimeout(() => setCurrent(value), delay);
    return () => window.clearTimeout(id);
  }, [value, delay]);
  return current;
}

/** Startet einen Hintergrundjob (z. B. „Alle Geräte abfragen“) und meldet das Ergebnis. */
export function useStartJob() {
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<{ kind: "success" | "error"; text: string } | null>(null);
  const start = async (kind: string, done: string) => {
    setMessage(null);
    try {
      await api.post("/jobs", { kind });
      setMessage({ kind: "success", text: done });
      await queryClient.invalidateQueries({ queryKey: ["jobs"] });
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };
  return { start, message };
}
