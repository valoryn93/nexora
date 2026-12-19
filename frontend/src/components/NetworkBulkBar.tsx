import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, errorMessage } from "../api/client";
import { NETWORK_KIND_LABEL } from "../api/inventory";
import { useSites } from "../api/knowledge";
import { Alert, Button, Field, Select } from "./ui";

type Target = "site_id" | "kind" | "dns_suffix";

const TARGET_LABEL: Record<Target, string> = {
  site_id: "Standort",
  kind: "Netzart",
  dns_suffix: "DNS-Suffix",
};

type BulkResult = { updated: number; unchanged: number };

/** Sammeländerung für die in der Netzliste markierten Netze (nur für Admins eingeblendet). */
export default function NetworkBulkBar({ ids, onClear }: { ids: string[]; onClear: () => void }) {
  const queryClient = useQueryClient();
  const sites = useSites();
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState<Target>("site_id");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const apply = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api.post<BulkResult>("/networks/bulk-update", {
        ids,
        changes: { [target]: value.trim() === "" ? null : value.trim() },
      });
      await queryClient.invalidateQueries({ queryKey: ["networks"] });
      setDone(`${result.updated} geändert, ${result.unchanged} unverändert.`);
      setOpen(false);
      setValue("");
      onClear();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const count = ids.length;

  return (
    <div className="flex flex-col gap-3">
      {done && <Alert kind="success">{done}</Alert>}
      {count > 0 && (
        <div
          role="region"
          aria-label="Sammeländerung"
          className="flex flex-col gap-3 rounded-xl border border-sky-300 bg-sky-50 p-3 dark:border-sky-800 dark:bg-sky-950/40"
        >
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-sm font-medium">{count === 1 ? "1 Netz ausgewählt" : `${count} Netze ausgewählt`}</span>
            {!open && (
              <Button size="sm" onClick={() => { setOpen(true); setDone(null); }}>
                Gemeinsam zuordnen …
              </Button>
            )}
            <Button size="sm" variant="ghost" onClick={() => { setOpen(false); setError(null); onClear(); }}>
              Auswahl aufheben
            </Button>
          </div>
          {open && (
            <div className="grid gap-3 sm:grid-cols-[1fr_2fr_auto] sm:items-end">
              <Select
                label="Was ändern?"
                value={target}
                onChange={(e) => { setTarget(e.target.value as Target); setValue(""); }}
              >
                {(Object.keys(TARGET_LABEL) as Target[]).map((key) => (
                  <option key={key} value={key}>{TARGET_LABEL[key]}</option>
                ))}
              </Select>
              {target === "dns_suffix" ? (
                <Field
                  label="DNS-Suffix"
                  maxLength={253}
                  placeholder="home.lan"
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  hint="Leer lassen, um das Suffix zu entfernen"
                />
              ) : target === "kind" ? (
                <Select label="Netzart" value={value} onChange={(e) => setValue(e.target.value)}>
                  <option value="">– keine (entfernen) –</option>
                  {Object.entries(NETWORK_KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
                </Select>
              ) : (
                <Select label="Standort" value={value} onChange={(e) => setValue(e.target.value)}>
                  <option value="">– keiner (entfernen) –</option>
                  {sites.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </Select>
              )}
              <div className="flex gap-2">
                <Button onClick={apply} disabled={busy}>Anwenden</Button>
                <Button variant="secondary" onClick={() => { setOpen(false); setError(null); }}>Abbrechen</Button>
              </div>
            </div>
          )}
          {open && (
            <p className="text-xs text-slate-600 dark:text-slate-400">
              Gilt für alle ausgewählten Netze, ganz oder gar nicht: scheitert eines, bleibt alles unverändert.
            </p>
          )}
          {error && <Alert>{error}</Alert>}
        </div>
      )}
    </div>
  );
}
