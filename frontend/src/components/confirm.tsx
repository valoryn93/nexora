/** Bestätigungsdialog als Ersatz für window.confirm: eigener Dialog im Stil der Oberfläche,
 * mit Fokus auf „Abbrechen“, Escape bricht ab. Aufruf: `if (!(await confirmDialog({...}))) return;` */
import { useEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import { Button } from "./ui";

export type ConfirmOptions = {
  title: string;
  message?: string | undefined;
  details?: string[] | undefined;
  confirmLabel?: string | undefined;
  danger?: boolean | undefined;
};

function Dialog({ options, onClose }: { options: ConfirmOptions; onClose: (ok: boolean) => void }) {
  const cancel = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    cancel.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose(false);
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/50 p-4" onMouseDown={(e) => e.target === e.currentTarget && onClose(false)}>
      <div role="alertdialog" aria-modal="true" aria-labelledby="confirm-title" aria-describedby="confirm-message" className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-5 shadow-xl dark:border-slate-800 dark:bg-slate-900">
        <h2 id="confirm-title" className="text-lg font-semibold">{options.title}</h2>
        <div id="confirm-message" className="mt-2 text-sm text-slate-700 dark:text-slate-300">
          {options.message && <p>{options.message}</p>}
          {options.details && options.details.length > 0 && (
            <ul className="mt-2 max-h-48 list-disc overflow-auto pl-5 font-mono text-xs">
              {options.details.map((d) => <li key={d}>{d}</li>)}
            </ul>
          )}
        </div>
        <div className="mt-5 flex justify-end gap-2">
          <Button ref={cancel} variant="secondary" onClick={() => onClose(false)}>Abbrechen</Button>
          <Button variant={options.danger ? "danger" : "primary"} onClick={() => onClose(true)}>
            {options.confirmLabel ?? "Bestätigen"}
          </Button>
        </div>
      </div>
    </div>
  );
}

export function confirmDialog(options: ConfirmOptions): Promise<boolean> {
  return new Promise((resolve) => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    const previous = document.activeElement as HTMLElement | null;
    const close = (ok: boolean) => {
      root.unmount();
      host.remove();
      previous?.focus?.();
      resolve(ok);
    };
    root.render(<Dialog options={options} onClose={close} />);
  });
}
