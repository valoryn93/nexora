/** Topologie: interaktive Karte (Cytoscape) mit Filtern, Listenansicht und manuellen Kanten. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import cytoscape, { type Core, type ElementDefinition } from "cytoscape";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, errorMessage } from "../api/client";
import { ASSET_TYPE_LABEL, type AssetPage } from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, Field, Select } from "../components/ui";

type Node = { id: string; kind: "asset" | "network"; label: string; asset_type: string; status: string; vlans: number[] };
type Edge = { id: string; source: string; target: string; kind: EdgeKind; label: string | null; manual_id: string | null };
type EdgeKind = "host" | "lldp" | "fdb" | "network" | "manual";
type Graph = { nodes: Node[]; edges: Edge[] };
type ManualEdge = { id: string; source_asset_id: string; source_name: string; target_asset_id: string; target_name: string; label: string | null };

const EDGE_LABEL: Record<EdgeKind, string> = {
  host: "Host → Gast",
  lldp: "LLDP",
  fdb: "MAC-Tabelle",
  network: "Netz",
  manual: "Manuell",
};

const EDGE_COLOR: Record<EdgeKind, string> = {
  host: "#64748b",
  lldp: "#0284c7",
  fdb: "#0d9488",
  network: "#a3a3a3",
  manual: "#d97706",
};

const TYPE_COLOR: Record<string, string> = {
  pve_node: "#7c3aed",
  lxc: "#8b5cf6",
  vm: "#a78bfa",
  pbs: "#6d28d9",
  switch: "#0284c7",
  router: "#0369a1",
  firewall: "#dc2626",
  access_point: "#0ea5e9",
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

function Map({ graph, onOpen }: { graph: Graph; onOpen: (node: Node) => void }) {
  const ref = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  useEffect(() => {
    if (!ref.current) return;
    const dark = document.documentElement.classList.contains("dark");
    const elements: ElementDefinition[] = [
      ...graph.nodes.map((n) => ({ data: { id: n.id, label: n.label, color: TYPE_COLOR[n.asset_type] ?? "#475569", shape: n.kind === "network" ? "round-rectangle" : "ellipse" } })),
      ...graph.edges.map((e) => ({ data: { id: e.id, source: e.source, target: e.target, label: e.label ?? "", color: EDGE_COLOR[e.kind] } })),
    ];
    const instance = cytoscape({
      container: ref.current,
      elements,
      wheelSensitivity: 0.3,
      style: [
        { selector: "node", style: { "background-color": "data(color)", label: "data(label)", shape: "data(shape)" as never, "font-size": 11, color: dark ? "#e2e8f0" : "#0f172a", "text-valign": "bottom", "text-margin-y": 4, width: 26, height: 26 } },
        { selector: "edge", style: { width: 2, "line-color": "data(color)", "curve-style": "bezier", label: "data(label)", "font-size": 8, color: dark ? "#94a3b8" : "#475569", "text-rotation": "autorotate" } },
        { selector: ":selected", style: { "border-width": 3, "border-color": "#f59e0b" } },
      ],
      layout: { name: "cose", animate: false, nodeRepulsion: () => 9000, idealEdgeLength: () => 90 },
    });
    instance.on("tap", "node", (event) => {
      const node = graph.nodes.find((n) => n.id === event.target.id());
      if (node) onOpen(node);
    });
    cy.current = instance;
    return () => instance.destroy();
  }, [graph, onOpen]);
  return (
    <div className="flex flex-col gap-2">
      <div ref={ref} role="img" aria-label="Topologie-Karte" className="relative h-[65vh] w-full rounded-xl border border-slate-200 dark:border-slate-800" />
      <div><Button variant="secondary" onClick={() => cy.current?.fit(undefined, 30)}>Ansicht einpassen</Button></div>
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
          className="mb-4 grid gap-3 sm:grid-cols-4"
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
              <Button variant="ghost" className="min-h-8 px-2" onClick={async () => { await api.delete(`/topology/edges/${e.id}`); await refresh(); }}>
                Entfernen
              </Button>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

export default function TopologyPage() {
  const { me } = useAuth();
  const navigate = useNavigate();
  const graph = useQuery({ queryKey: ["topology", "graph"], queryFn: () => api.get<Graph>("/topology") });
  const [kinds, setKinds] = useState<Set<EdgeKind>>(new Set(["host", "lldp", "fdb", "manual"]));
  const [showNetworks, setShowNetworks] = useState(false);
  const [vlan, setVlan] = useState("");
  const [type, setType] = useState("");
  const [asList, setAsList] = useState(() => !canvasAvailable());

  const data = graph.data;
  const filtered = useMemo(() => (data ? filterGraph(data, kinds, showNetworks, vlan, type) : null), [data, kinds, showNetworks, vlan, type]);
  const names = useMemo(() => Object.fromEntries((data?.nodes ?? []).map((n) => [n.id, n.label])), [data]);
  const vlans = useMemo(() => [...new Set((data?.nodes ?? []).flatMap((n) => n.vlans))].sort((a, b) => a - b), [data]);
  const types = useMemo(() => [...new Set((data?.nodes ?? []).filter((n) => n.kind === "asset").map((n) => n.asset_type))].sort(), [data]);
  const open = useMemo(
    () => (node: Node) => navigate(node.kind === "network" ? `/netze/${node.id.slice(4)}` : `/assets/${node.id}`),
    [navigate],
  );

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
          {filtered.nodes.length} Knoten, {filtered.edges.length} Verbindungen. Ein Klick auf einen Knoten öffnet das Asset.
        </p>
      )}
      {filtered && (asList ? <Card title="Verbindungen"><EdgeList graph={filtered} names={names} /></Card> : <Map graph={filtered} onOpen={open} />)}
      <ManualEdges admin={me?.role === "admin"} />
    </>
  );
}
