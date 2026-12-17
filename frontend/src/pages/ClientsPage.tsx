/** Netzwerk-Clients aus DHCP-Leases und ARP (OPNsense). */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { useDebounced } from "../components/hooks";
import { api, errorMessage } from "../api/client";
import { ASSET_TYPE_LABEL, type AssetType } from "../api/inventory";
import { SEEN_VIA_LABEL, type NetworkClient } from "../api/netdev";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Field, Select, formatDateTime } from "../components/ui";

type Show = "unknown" | "known" | "ignored" | "all";
type Result = { id: string; ok: boolean; asset_id: string | null; name: string | null; error: string | null };

export default function ClientsPage() {
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  const scanSince = params.get("scan");
  const scanTime = scanSince ? Date.parse(scanSince) : NaN;
  const fromScan = Number.isFinite(scanTime);
  const [show, setShow] = useState<Show>(fromScan ? "all" : "unknown");
  const [q, setQ] = useState("");
  const search = useDebounced(q.trim());
  const [assetType, setAssetType] = useState<AssetType>("client");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [message, setMessage] = useState<{ kind: "error" | "success"; text: string } | null>(null);
  const clients = useQuery({
    queryKey: ["network-clients", show, search],
    queryFn: () => api.get<NetworkClient[]>("/network-clients", { query: { show, q: search } }),
  });
  // Nach einem Scan: nur Geräte, die seit Scanbeginn gesehen wurden; neue zuerst.
  const isNew = (c: NetworkClient) => fromScan && Date.parse(c.first_seen_at) >= scanTime - 5000;
  const items = fromScan
    ? (clients.data ?? [])
        .filter((c) => Date.parse(c.last_seen_at) >= scanTime - 5000)
        .sort((a, b) => Number(isNew(b)) - Number(isNew(a)))
    : clients.data ?? [];
  const newCount = items.filter(isNew).length;
  const chosen = items.filter((c) => selected.has(c.id)).map((c) => c.id);
  const selectable = admin && (show === "unknown" || show === "ignored");

  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const done = async (text: string, kind: "error" | "success" = "success") => {
    setMessage({ kind, text });
    setSelected(new Set());
    await queryClient.invalidateQueries({ queryKey: ["network-clients"] });
    await queryClient.invalidateQueries({ queryKey: ["system", "summary"] });
  };

  const accept = async (ids: string[]) => {
    setMessage(null);
    try {
      const results = await api.post<Result[]>("/network-clients/accept", { ids, asset_type: assetType });
      const failed = results.filter((r) => !r.ok);
      await done(
        failed.length
          ? `${results.length - failed.length} übernommen, ${failed.length} fehlgeschlagen: ${failed.map((r) => r.error).join("; ")}`
          : `${results.length} Gerät(e) als ${ASSET_TYPE_LABEL[assetType]} übernommen.`,
        failed.length ? "error" : "success",
      );
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };

  const ignore = async (ids: string[], ignored: boolean) => {
    setMessage(null);
    try {
      const { changed } = await api.post<{ changed: number }>("/network-clients/ignore", { ids, ignored });
      await done(ignored ? `${changed} Gerät(e) ignoriert.` : `${changed} Gerät(e) wieder angezeigt.`);
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Netzwerk-Clients</h1>
      <p className="text-sm text-slate-600 dark:text-slate-400">
        Geräte aus DHCP-Leases und ARP-Tabelle der OPNsense sowie aus dem Netzwerkscan. Einträge, die 30 Tage nicht gesehen wurden, entfallen.
      </p>
      {fromScan && (
        <Alert kind="success">
          Ergebnis des Scans vom {formatDateTime(scanSince)}: {items.length} Gerät(e) erreichbar, davon {newCount} neu.{" "}
          <button type="button" className="underline" onClick={() => { setParams({}, { replace: true }); setShow("unknown"); }}>
            Alle Clients anzeigen
          </button>
        </Alert>
      )}
      <div role="search" className="flex flex-wrap items-end gap-2">
        <Select label="Anzeigen" value={show} onChange={(e) => { setShow(e.target.value as Show); setSelected(new Set()); }}>
          <option value="unknown">Unbekannte Geräte</option>
          <option value="known">Bekannte (Asset vorhanden)</option>
          <option value="ignored">Ignorierte</option>
          <option value="all">Alle</option>
        </Select>
        <Field label="Suche" type="search" hint="Hostname, Hersteller, IP- oder MAC-Adresse" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      {message && <Alert kind={message.kind}>{message.text}</Alert>}
      {clients.error && <Alert>{errorMessage(clients.error)}</Alert>}
      {selectable && items.length > 0 && (
        <div className="flex flex-wrap items-end gap-2">
          <Button variant="secondary" onClick={() => setSelected(chosen.length === items.length ? new Set() : new Set(items.map((c) => c.id)))}>
            {chosen.length === items.length ? "Auswahl aufheben" : "Alle auswählen"}
          </Button>
          {show === "unknown" && (
            <>
              <Select label="Als Typ" value={assetType} onChange={(e) => setAssetType(e.target.value as AssetType)}>
                {Object.entries(ASSET_TYPE_LABEL).map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </Select>
              <Button disabled={!chosen.length} onClick={() => accept(chosen)}>Als Asset übernehmen ({chosen.length})</Button>
              <Button variant="ghost" disabled={!chosen.length} onClick={() => ignore(chosen, true)}>Ignorieren</Button>
            </>
          )}
          {show === "ignored" && (
            <Button disabled={!chosen.length} onClick={() => ignore(chosen, false)}>Wieder anzeigen ({chosen.length})</Button>
          )}
        </div>
      )}
      {items.length === 0 && !clients.isPending && (
        <p className="text-sm text-slate-600 dark:text-slate-400">Keine Geräte. Clients liefert eine OPNsense-Quelle unter Discovery.</p>
      )}
      <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
        {items.map((c) => (
          <li key={c.id} className={`flex flex-wrap items-center justify-between gap-2 px-4 py-3 ${isNew(c) ? "bg-emerald-50/60 dark:bg-emerald-950/30" : ""}`}>
            <div className="flex items-center gap-3">
              {selectable && (
                <input type="checkbox" className="h-5 w-5" aria-label={`${c.hostname ?? c.mac ?? c.address} auswählen`} checked={selected.has(c.id)} onChange={() => toggle(c.id)} />
              )}
              <div>
                <p className="font-medium">
                  {c.asset_id ? (
                    <Link to={`/assets/${c.asset_id}`} className="text-sky-700 underline dark:text-sky-400">{c.hostname ?? c.mac ?? c.address}</Link>
                  ) : (
                    c.hostname ?? <span className="font-mono">{c.mac ?? c.address}</span>
                  )}
                </p>
                <p className="text-sm text-slate-600 dark:text-slate-400">
                  <span className="font-mono">{c.address ?? "–"}</span>
                  {c.mac && <> · <span className="font-mono">{c.mac}</span></>}
                  {c.vendor && ` · ${c.vendor}`}
                  {c.interface && ` · ${c.interface}`}
                  {c.open_ports.length > 0 && ` · Ports ${c.open_ports.join(", ")}`}
                </p>
              </div>
            </div>
            <div className="flex flex-col items-end gap-1 text-xs text-slate-600 dark:text-slate-400">
              {isNew(c) && <Badge tone="good">neu</Badge>}
              <Badge tone={c.seen_via === "dhcp-static" ? "info" : "neutral"}>{SEEN_VIA_LABEL[c.seen_via] ?? c.seen_via}</Badge>
              <span>zuletzt {formatDateTime(c.last_seen_at)}</span>
            </div>
          </li>
        ))}
      </ul>
    </>
  );
}
