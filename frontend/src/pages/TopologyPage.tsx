/** Topologie: interaktive Karte (Cytoscape) mit Filtern, Listenansicht und manuellen Kanten. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import cytoscape, { type Core, type ElementDefinition } from "cytoscape";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { api, errorMessage } from "../api/client";
import { ASSET_TYPE_LABEL, type AssetPage } from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, Field, Select } from "../components/ui";
import { iconFor } from "./topologyIcons";
import StatusDot, { type Health } from "../components/StatusDot";
import type { AssetDetail } from "../api/inventory";
import { computeLayout } from "./topologyLayout";

type Node = { id: string; kind: "asset" | "network"; label: string; asset_type: string; status: string; health?: Health; vlans: number[] };
type Edge = { id: string; source: string; target: string; kind: EdgeKind; label: string | null; manual_id: string | null };
type EdgeKind = "host" | "connected" | "lldp" | "fdb" | "network" | "manual";
type Graph = { nodes: Node[]; edges: Edge[] };
type ManualEdge = { id: string; source_asset_id: string; source_name: string; target_asset_id: string; target_name: string; label: string | null };

const EDGE_LABEL: Record<EdgeKind, string> = {
  host: "Host → Gast",
  connected: "Verbunden mit",
  lldp: "LLDP",
  fdb: "MAC-Tabelle",
  network: "Netz",
  manual: "Manuell",
};


const TYPE_COLOR: Record<string, string> = {
  pve_node: "#7c3aed",
  lxc: "#8b5cf6",
  vm: "#6366f1",
  pbs: "#6d28d9",
  server: "#475569",
  nas: "#0f766e",
  switch: "#0284c7",
  router: "#0369a1",
  firewall: "#dc2626",
  access_point: "#0ea5e9",
  home_assistant: "#0891b2",
  printer: "#64748b",
  client: "#64748b",
  ups: "#ca8a04",
  network: "#94a3b8",
};

function canvasAvailable(): boolean {
  try {
    return document.createElement("canvas").getContext("2d") !== null;
  } catch {
    return false;
  }
}

function filterGraph(graph: Graph, kinds: Set<EdgeKind>, showNetworks: boolean, vlan: string, type: string): Graph {
  let nodes = graph.nodes.filter((n) => showNetworks || n.kind !== "network");
  if (type) nodes = nodes.filter((n) => n.kind === "network" || n.asset_type === type);
  if (vlan) nodes = nodes.filter((n) => n.vlans.includes(Number(vlan)));
  const ids = new Set(nodes.map((n) => n.id));
  const edges = graph.edges.filter((e) => kinds.has(e.kind) && ids.has(e.source) && ids.has(e.target));
  if (type || vlan) {
    // Ohne Verbindung dargestellte Netze ausblenden, wenn gefiltert wird
    const linked = new Set(edges.flatMap((e) => [e.source, e.target]));
    nodes = nodes.filter((n) => n.kind !== "network" || linked.has(n.id));
  }
  return { nodes, edges };
}

/**
 * Beschriftungen stehen nicht auf den Linien, sondern unter dem Namen des angeschlossenen
 * Geräts: beim Gast Bridge/VLAN, beim Gerät unter einem Switch der Port (wie in UniFi).
 */
function nodeDetails(graph: Graph, positions: Record<string, { x: number; y: number }>): Record<string, string> {
  const details: Record<string, string[]> = {};
  for (const e of graph.edges) {
    if (!e.label || e.kind === "network") continue;
    const s = positions[e.source];
    const t = positions[e.target];
    if (!s || !t) continue;
    // das tiefer (bzw. rechts) liegende Ende ist das angeschlossene Gerät
    const child = e.kind === "host" || t.y > s.y || (t.y === s.y && t.x > s.x) ? e.target : e.source;
    const text = e.kind === "host" ? e.label : `↑ ${e.label}`;
    details[child] = [...(details[child] ?? []), text];
  }
  return Object.fromEntries(Object.entries(details).map(([id, lines]) => [id, lines.slice(0, 2).join("\n")]));
}

function Map({ graph, onOpen }: { graph: Graph; onOpen: (node: Node | null) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  useEffect(() => {
    if (!ref.current) return;
    const dark = document.documentElement.classList.contains("dark");
    const ink = dark ? "#e2e8f0" : "#0f172a";
    const surface = dark ? "#0f172a" : "#ffffff";
    const line = dark ? "#475569" : "#cbd5e1";
    const positions = computeLayout(graph.nodes, graph.edges);
    const guests = new Set(graph.edges.filter((e) => e.kind === "host").map((e) => e.target));
    const detail = nodeDetails(graph, positions);
    const elements: ElementDefinition[] = [
      ...graph.nodes.map((n) => {
        const color = TYPE_COLOR[n.asset_type] ?? (dark ? "#94a3b8" : "#475569");
        const guest = guests.has(n.id);
        return {
          data: {
            id: n.id,
            label: detail[n.id] ? `${n.label}\n${detail[n.id]}` : n.label,
            icon: iconFor(n.asset_type, color),
            accent: color,
          },
          position: positions[n.id] ?? { x: 0, y: 0 },
          classes: [guest ? "guest" : "device", n.kind === "network" ? "network" : "", n.status === "missing" ? "missing" : "", n.health ? `health-${n.health}` : ""].join(" "),
        };
      }),
      ...graph.edges
        .filter((e) => positions[e.source] && positions[e.target])
        .map((e) => ({ data: { id: e.id, source: e.source, target: e.target }, classes: e.kind })),
    ];
    const instance = cytoscape({
      container: ref.current,
      elements,
      wheelSensitivity: 0.25,
      minZoom: 0.2,
      maxZoom: 2.5,
      autoungrabify: false,
      style: [
        {
          selector: "node",
          style: {
            shape: "round-rectangle",
            width: 38,
            height: 38,
            "background-color": surface,
            "background-image": "data(icon)",
            "background-width": "62%",
            "background-height": "62%",
            "border-width": 1,
            "border-color": line,
            label: "data(label)",
            "font-size": 10.5,
            "font-family": "ui-sans-serif, system-ui, sans-serif",
            color: ink,
            "text-valign": "bottom",
            "text-margin-y": 6,
            "text-wrap": "wrap",
            "text-max-width": "170px",
            "line-height": 1.3,
            // Linien laufen hinter der Beschriftung durch, nicht über den Text
            "text-background-color": surface,
            "text-background-opacity": 1,
            "text-background-padding": "2px",
            "text-background-shape": "roundrectangle",
          },
        },
        {
          selector: "node.guest",
          style: {
            width: 26,
            height: 26,
            "text-valign": "center",
            "text-halign": "right",
            "text-margin-x": 8,
            "text-margin-y": 0,
            "text-wrap": "wrap",
            "text-max-width": "170px",
            "font-size": 10,
            "line-height": 1.35,
          },
        },
        { selector: "node.network", style: { shape: "round-rectangle", width: 44, height: 30, "border-style": "dashed" } },
        { selector: "node.missing", style: { opacity: 0.45, "border-style": "dashed" } },
        // Statusampel als Rahmen: rot fehlt, gelb länger nicht gesehen
        { selector: "node.health-missing", style: { "border-width": 2, "border-color": "#dc2626" } },
        { selector: "node.health-stale", style: { "border-width": 2, "border-color": "#f59e0b" } },
        { selector: "node:selected", style: { "border-width": 2, "border-color": "#0e7490" } },
        { selector: "node:active", style: { "overlay-opacity": 0 } },
        {
          selector: "edge",
          style: {
            width: 1.2,
            "line-color": line,
            "curve-style": "taxi",
            "taxi-direction": "downward",
            "taxi-turn": "50%",
          },
        },
        // Gäste: senkrechter Strang unter dem Host, waagerecht zum Gast
        { selector: "edge.host", style: { "taxi-turn": "100%", "target-endpoint": "-50% 0%", "source-endpoint": "0% 50%" } },
        { selector: "edge.connected", style: { width: 1.6 } },
        { selector: "edge.lldp", style: { "line-color": dark ? "#38bdf8" : "#0284c7", width: 1.6 } },
        { selector: "edge.manual", style: { "line-style": "dashed", "line-color": "#d97706" } },
        { selector: "edge.network", style: { "line-style": "dotted" } },
      ],
      layout: { name: "preset", fit: true, padding: 40 },
    });
    instance.on("tap", "node", (event) => {
      const node = graph.nodes.find((n) => n.id === event.target.id());
      if (node) onOpen(node);
    });
    instance.on("tap", (event) => {
      if (event.target === instance) onOpen(null);
    });
    cy.current = instance;
    // Breite ändert sich, wenn die Seitenleiste erscheint: Zeichenfläche nachführen.
    const observer = typeof ResizeObserver === "undefined" ? null : new ResizeObserver(() => instance.resize());
    if (ref.current) observer?.observe(ref.current);
    return () => {
      observer?.disconnect();
      instance.destroy();
    };
  }, [graph, onOpen]);
  return (
    <div className="flex min-w-0 flex-col gap-2">
      <div
        ref={ref}
        role="img"
        aria-label="Topologie-Karte"
        className="topology-canvas relative h-[70vh] w-full rounded-xl border border-slate-200 dark:border-slate-800"
      />
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" size="sm" onClick={() => cy.current?.fit(undefined, 40)}>Ansicht einpassen</Button>
          <Button variant="secondary" size="sm" onClick={() => {
            const instance = cy.current;
            if (!instance) return;
            const dark = document.documentElement.classList.contains("dark");
            const blob = instance.png({ output: "blob", full: true, scale: 2, bg: dark ? "#0f172a" : "#ffffff" });
            const url = URL.createObjectURL(blob);
            const a = document.createElement("a");
            a.href = url;
            a.download = `nexora-topologie-${new Date().toISOString().slice(0, 10)}.png`;
            document.body.appendChild(a);
            a.click();
            a.remove();
            window.setTimeout(() => URL.revokeObjectURL(url), 1000);
          }}>Als Bild (PNG)</Button>
        </div>
        <ul className="flex flex-wrap gap-3 text-xs text-slate-600 dark:text-slate-400">
          <li className="flex items-center gap-1.5"><span className="inline-block h-0.5 w-5 bg-sky-600" />LLDP</li>
          <li className="flex items-center gap-1.5"><span className="inline-block h-0.5 w-5 bg-slate-300 dark:bg-slate-600" />MAC-Tabelle / Host</li>
          <li className="flex items-center gap-1.5"><span className="inline-block w-5 border-t border-dashed border-amber-600" />Manuell</li>
          <li className="flex items-center gap-1.5"><span className="inline-block h-3 w-3 rounded border-2 border-amber-500" />länger nicht gesehen</li>
          <li className="flex items-center gap-1.5"><span className="inline-block h-3 w-3 rounded border-2 border-red-600" />fehlt</li>
        </ul>
      </div>
    </div>
  );
}

function EdgeList({ graph, names }: { graph: Graph; names: Record<string, string> }) {
  return (
    <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
      {graph.edges.map((e) => (
        <li key={e.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
          <span>
            {names[e.source] ?? e.source} — {names[e.target] ?? e.target}
            {e.label && <span className="ml-2 text-xs text-slate-600 dark:text-slate-400">{e.label}</span>}
          </span>
          <Badge>{EDGE_LABEL[e.kind]}</Badge>
        </li>
      ))}
    </ul>
  );
}

function ManualEdges({ admin }: { admin: boolean }) {
  const queryClient = useQueryClient();
  const edges = useQuery({ queryKey: ["topology", "edges"], queryFn: () => api.get<ManualEdge[]>("/topology/edges") });
  const assets = useQuery({ queryKey: ["assets", "all"], queryFn: () => api.get<AssetPage>("/assets", { query: { limit: 500 } }), enabled: admin });
  const [source, setSource] = useState("");
  const [target, setTarget] = useState("");
  const [label, setLabel] = useState("");
  const [error, setError] = useState<string | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["topology"] });

  return (
    <Card title="Manuelle Verbindungen">
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">Für Verbindungen, die keine Discovery erkennt (z. B. Geräte ohne LLDP). Sie bleiben bei jeder Discovery erhalten.</p>
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      {admin && (
        <form
          className="mb-4 grid gap-3 sm:grid-cols-4 items-end"
          onSubmit={async (e) => {
            e.preventDefault();
            setError(null);
            try {
              await api.post("/topology/edges", { source_asset_id: source, target_asset_id: target, label: label.trim() || null });
              setLabel("");
              await refresh();
            } catch (err) {
              setError(errorMessage(err));
            }
          }}
        >
          <Select label="Von" value={source} onChange={(e) => setSource(e.target.value)}>
            <option value="">– wählen –</option>
            {assets.data?.items.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </Select>
          <Select label="Nach" value={target} onChange={(e) => setTarget(e.target.value)}>
            <option value="">– wählen –</option>
            {assets.data?.items.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
          </Select>
          <Field label="Beschriftung" value={label} onChange={(e) => setLabel(e.target.value)} hint="z. B. Port oder Kabel" />
          <div className="flex items-end"><Button type="submit" disabled={!source || !target}>Verbinden</Button></div>
        </form>
      )}
      {edges.data?.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">Keine manuellen Verbindungen.</p>}
      <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
        {edges.data?.map((e) => (
          <li key={e.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
            <span>
              <Link to={`/assets/${e.source_asset_id}`} className="text-sky-700 underline dark:text-sky-400">{e.source_name}</Link>
              {" — "}
              <Link to={`/assets/${e.target_asset_id}`} className="text-sky-700 underline dark:text-sky-400">{e.target_name}</Link>
              {e.label && <span className="ml-2 text-xs text-slate-600 dark:text-slate-400">{e.label}</span>}
            </span>
            {admin && (
              <Button variant="ghost" size="sm" onClick={async () => { await api.delete(`/topology/edges/${e.id}`); await refresh(); }}>
                Entfernen
              </Button>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** Kurzinfo zum gewählten Knoten, ohne die Karte zu verlassen. */
function NodePanel({ node, graph, names, onClose }: { node: Node; graph: Graph; names: Record<string, string>; onClose: () => void }) {
  const asset = node.kind === "asset";
  const detail = useQuery({
    queryKey: ["asset", node.id],
    queryFn: () => api.get<AssetDetail>(`/assets/${node.id}`),
    enabled: asset,
  });
  const links = graph.edges.filter((e) => e.source === node.id || e.target === node.id);
  const to = asset ? `/assets/${node.id}` : `/netze/${node.id.slice(4)}`;
  return (
    <aside aria-label={`Details zu ${node.label}`} className="flex flex-col gap-3 self-start rounded-xl border border-slate-200 p-4 text-sm dark:border-slate-800">
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <h2 className="truncate text-base font-semibold" title={node.label}>{node.label}</h2>
          <p className="text-slate-600 dark:text-slate-400">{asset ? ASSET_TYPE_LABEL[node.asset_type as keyof typeof ASSET_TYPE_LABEL] ?? node.asset_type : "Netz"}</p>
        </div>
        <Button variant="ghost" size="sm" onClick={onClose} aria-label="Details schließen">✕</Button>
      </div>
      {asset && node.health && <StatusDot health={node.health} withLabel />}
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
        {detail.data?.network.primary_address && (<><dt className="text-slate-600 dark:text-slate-400">Adresse</dt><dd className="font-mono text-xs">{detail.data.network.primary_address}</dd></>)}
        {detail.data?.asset.hostname && (<><dt className="text-slate-600 dark:text-slate-400">Hostname</dt><dd>{detail.data.asset.hostname}</dd></>)}
        {detail.data?.parent && (<><dt className="text-slate-600 dark:text-slate-400">Läuft auf</dt><dd>{detail.data.parent.name}</dd></>)}
        {detail.data?.connected_to && (<><dt className="text-slate-600 dark:text-slate-400">Verbunden mit</dt><dd>{detail.data.connected_to.name}</dd></>)}
        {node.vlans.length > 0 && (<><dt className="text-slate-600 dark:text-slate-400">VLAN</dt><dd>{node.vlans.join(", ")}</dd></>)}
      </dl>
      {links.length > 0 && (
        <div>
          <h3 className="mb-1 font-medium">Verbindungen ({links.length})</h3>
          <ul className="max-h-48 overflow-y-auto">
            {links.map((e) => {
              const other = e.source === node.id ? e.target : e.source;
              return (
                <li key={e.id} className="flex justify-between gap-2 py-0.5">
                  <span className="truncate">{names[other] ?? other}</span>
                  <span className="shrink-0 text-xs text-slate-500">{e.label ?? EDGE_LABEL[e.kind]}</span>
                </li>
              );
            })}
          </ul>
        </div>
      )}
      <Link to={to} className="inline-flex h-9 items-center justify-center rounded-lg bg-sky-700 px-3 text-sm font-medium text-white hover:bg-sky-800 dark:bg-sky-600">
        {asset ? "Asset öffnen" : "Netz öffnen"}
      </Link>
    </aside>
  );
}

export default function TopologyPage() {
  const { me } = useAuth();
  const [selected, setSelected] = useState<Node | null>(null);
  const graph = useQuery({ queryKey: ["topology", "graph"], queryFn: () => api.get<Graph>("/topology") });
  const [kinds, setKinds] = useState<Set<EdgeKind>>(new Set(["host", "connected", "lldp", "fdb", "manual"]));
  const [showNetworks, setShowNetworks] = useState(false);
  const [vlan, setVlan] = useState("");
  const [type, setType] = useState("");
  const [asList, setAsList] = useState(() => !canvasAvailable());

  const data = graph.data;
  const filtered = useMemo(() => (data ? filterGraph(data, kinds, showNetworks, vlan, type) : null), [data, kinds, showNetworks, vlan, type]);
  const names = useMemo(() => Object.fromEntries((data?.nodes ?? []).map((n) => [n.id, n.label])), [data]);
  const vlans = useMemo(() => [...new Set((data?.nodes ?? []).flatMap((n) => n.vlans))].sort((a, b) => a - b), [data]);
  const types = useMemo(() => [...new Set((data?.nodes ?? []).filter((n) => n.kind === "asset").map((n) => n.asset_type))].sort(), [data]);
  const open = useMemo(() => (node: Node | null) => setSelected(node), []);

  const toggle = (kind: EdgeKind) =>
    setKinds((prev) => {
      const next = new Set(prev);
      if (next.has(kind)) next.delete(kind);
      else next.add(kind);
      return next;
    });

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Topologie</h1>
      {graph.error && <Alert>{errorMessage(graph.error)}</Alert>}
      <div className="flex flex-wrap items-end gap-3">
        <fieldset className="flex flex-wrap gap-3 text-sm">
          <legend className="sr-only">Verbindungsarten</legend>
          {(Object.keys(EDGE_LABEL) as EdgeKind[]).filter((k) => k !== "network").map((kind) => (
            <label key={kind} className="flex items-center gap-1.5">
              <input type="checkbox" className="h-4 w-4" checked={kinds.has(kind)} onChange={() => toggle(kind)} />
              {EDGE_LABEL[kind]}
            </label>
          ))}
          <label className="flex items-center gap-1.5">
            <input type="checkbox" className="h-4 w-4" checked={showNetworks} onChange={(e) => { setShowNetworks(e.target.checked); toggle("network"); }} />
            Netze
          </label>
        </fieldset>
        <Select label="VLAN" value={vlan} onChange={(e) => setVlan(e.target.value)}>
          <option value="">alle</option>
          {vlans.map((v) => <option key={v} value={v}>VLAN {v}</option>)}
        </Select>
        <Select label="Typ" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="">alle</option>
          {types.map((t) => <option key={t} value={t}>{ASSET_TYPE_LABEL[t as keyof typeof ASSET_TYPE_LABEL] ?? t}</option>)}
        </Select>
        <Button variant="secondary" onClick={() => setAsList(!asList)}>{asList ? "Als Karte" : "Als Liste"}</Button>
      </div>
      {filtered && (
        <p className="text-sm text-slate-600 dark:text-slate-400">
          {filtered.nodes.length} Knoten, {filtered.edges.length} Verbindungen. Ein Klick auf einen Knoten zeigt Details.
        </p>
      )}
      {filtered && (asList ? (
        <Card title="Verbindungen"><EdgeList graph={filtered} names={names} /></Card>
      ) : (
        <div className={`grid gap-4 ${selected ? "lg:grid-cols-[1fr_18rem]" : ""}`}>
          <Map graph={filtered} onOpen={open} />
          {selected && <NodePanel key={selected.id} node={selected} graph={filtered} names={names} onClose={() => setSelected(null)} />}
        </div>
      ))}
      <ManualEdges admin={me?.role === "admin"} />
    </>
  );
}
