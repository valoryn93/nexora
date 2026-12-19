import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api, errorMessage } from "../api/client";
import { ASSET_TYPE_LABEL, type AssetPage, type AssetType } from "../api/inventory";
import { useSites } from "../api/knowledge";
import { Alert, Button, Field, Select } from "./ui";

// Geräte, auf denen nichts laufen kann – nur als „Verbunden mit“ wählbar (wie im Backend)
const NOT_A_HOST = new Set<AssetType>(["router", "firewall", "switch", "access_point", "printer", "iot", "client", "ups"]);

type Target = "connected_to_id" | "parent_id" | "site_id" | "role";

const TARGET_LABEL: Record<Target, string> = {
  connected_to_id: "Verbunden mit",
  parent_id: "Läuft auf",
  site_id: "Standort",
  role: "Funktion",
};

type BulkResult = { updated: number; unchanged: number };

/** Sammeländerung für die in der Assetliste markierten Assets (nur für Admins eingeblendet). */
export default function AssetBulkBar({ ids, onClear }: { ids: string[]; onClear: () => void }) {
  const queryClient = useQueryClient();
  const sites = useSites();
  const assets = useQuery({
    queryKey: ["assets", "parents"],
    queryFn: () => api.get<AssetPage>("/assets", { query: { limit: 500 } }),
  });
  const [open, setOpen] = useState(false);
  const [target, setTarget] = useState<Target>("connected_to_id");
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const apply = async () => {
    setBusy(true);
    setError(null);
    try {
      const result = await api.post<BulkResult>("/assets/bulk-update", {
        ids,
        changes: { [target]: value.trim() === "" ? null : value.trim() },
      });
      await queryClient.invalidateQueries({ queryKey: ["assets"] });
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

  const options = (assets.data?.items ?? []).filter((a) => target !== "parent_id" || !NOT_A_HOST.has(a.asset_type));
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
            <span className="text-sm font-medium">{count === 1 ? "1 Asset ausgewählt" : `${count} Assets ausgewählt`}</span>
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
              {target === "role" ? (
                <Field
                  label="Funktion"
                  maxLength={200}
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  hint="Leer lassen, um die Funktion zu entfernen"
                />
              ) : target === "site_id" ? (
                <Select label="Standort" value={value} onChange={(e) => setValue(e.target.value)}>
                  <option value="">– keiner (entfernen) –</option>
                  {sites.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                </Select>
              ) : (
                <Select
                  label={TARGET_LABEL[target]}
                  value={value}
                  onChange={(e) => setValue(e.target.value)}
                  hint={target === "connected_to_id" ? "Gerät, hinter dem die Auswahl im Netz hängt" : "Host, auf dem die Auswahl läuft"}
                >
                  <option value="">– keinem (entfernen) –</option>
                  {options.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name} ({ASSET_TYPE_LABEL[a.asset_type]})
                    </option>
                  ))}
                </Select>
              )}
              <div className="flex gap-2">
                <Button onClick={apply} disabled={busy}>
                  Anwenden
                </Button>
                <Button variant="secondary" onClick={() => { setOpen(false); setError(null); }}>
                  Abbrechen
                </Button>
              </div>
            </div>
          )}
          {open && (
            <p className="text-xs text-slate-600 dark:text-slate-400">
              Gilt für alle ausgewählten Assets, ganz oder gar nicht: scheitert eines, bleibt alles unverändert.
              Zeigt die Auswahl auf eines der ausgewählten Assets, bleibt dieses dafür unverändert.
            </p>
          )}
          {error && <Alert>{error}</Alert>}
        </div>
      )}
    </div>
  );
}
