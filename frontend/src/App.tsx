import { useCallback, useEffect, useState } from "react";
import { fetchHealth, type HealthResult } from "./api/health";
import { applyTheme, loadTheme, nextTheme, saveTheme, type Theme } from "./theme";

const THEME_LABEL: Record<Theme, string> = {
  system: "Design: System",
  light: "Design: Hell",
  dark: "Design: Dunkel",
};

type State = { phase: "loading" } | { phase: "done"; result: HealthResult };

function StatusRow({ label, ok, text }: { label: string; ok: boolean; text: string }) {
  return (
    <div className="flex items-center justify-between py-3">
      <dt className="text-sm text-slate-600 dark:text-slate-400">{label}</dt>
      <dd className="flex items-center gap-2 font-medium">
        <span
          aria-hidden="true"
          className={`inline-block h-2.5 w-2.5 rounded-full ${ok ? "bg-emerald-500" : "bg-red-500"}`}
        />
        {text}
      </dd>
    </div>
  );
}

export default function App() {
  const [theme, setTheme] = useState<Theme>(() => loadTheme());
  const [state, setState] = useState<State>({ phase: "loading" });

  useEffect(() => {
    applyTheme(theme);
    if (theme !== "system" || typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => applyTheme("system");
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, [theme]);

  const load = useCallback((signal?: AbortSignal) => {
    setState({ phase: "loading" });
    fetchHealth(signal)
      .then((result) => setState({ phase: "done", result }))
      .catch((err: unknown) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        setState({ phase: "done", result: { kind: "error", message: "Unbekannter Fehler." } });
      });
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const toggleTheme = () => {
    const next = nextTheme(theme);
    saveTheme(next);
    setTheme(next);
  };

  return (
    <div className="mx-auto flex min-h-screen max-w-xl flex-col px-4 py-6 sm:py-12">
      <header className="mb-8 flex items-center justify-between gap-4">
        <h1 className="text-2xl font-semibold tracking-tight">Nexora</h1>
        <button
          type="button"
          onClick={toggleTheme}
          className="rounded-lg border border-slate-300 px-3 py-2 text-sm hover:bg-slate-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 dark:border-slate-700 dark:hover:bg-slate-800"
        >
          {THEME_LABEL[theme]}
        </button>
      </header>

      <main>
        <section
          aria-labelledby="status-heading"
          className="rounded-xl border border-slate-200 p-4 sm:p-6 dark:border-slate-800"
        >
          <div className="mb-2 flex items-center justify-between">
            <h2 id="status-heading" className="text-lg font-medium">
              Systemstatus
            </h2>
            <button
              type="button"
              onClick={() => load()}
              disabled={state.phase === "loading"}
              className="rounded-lg px-3 py-2 text-sm text-sky-700 hover:bg-sky-50 disabled:opacity-50 dark:text-sky-400 dark:hover:bg-slate-800"
            >
              Aktualisieren
            </button>
          </div>

          <div aria-live="polite">
            {state.phase === "loading" && (
              <p className="py-3 text-sm text-slate-600 dark:text-slate-400">Wird geprüft …</p>
            )}
            {state.phase === "done" && state.result.kind === "error" && (
              <p role="alert" className="py-3 text-sm text-red-700 dark:text-red-400">
                {state.result.message}
              </p>
            )}
            {state.phase === "done" && state.result.kind === "ok" && (
              <dl className="divide-y divide-slate-200 dark:divide-slate-800">
                <StatusRow
                  label="API"
                  ok={state.result.data.status === "ok"}
                  text={state.result.data.status === "ok" ? "Betriebsbereit" : "Eingeschränkt"}
                />
                <StatusRow
                  label="Datenbank"
                  ok={state.result.data.database === "ok"}
                  text={state.result.data.database === "ok" ? "Verbunden" : "Nicht erreichbar"}
                />
              </dl>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
