import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { createQueryClient } from "../App";
import { SECTIONS, itemActive, sectionFor } from "../components/Layout";
import { computeLayout, GUEST_INDENT, LEVEL } from "./topologyLayout";
import { ADMIN, READER, mockApi } from "../test/mockApi";

function renderAt(path: string) {
  window.history.pushState({}, "", path);
  return render(<App client={createQueryClient()} />);
}

beforeEach(() => {
  document.cookie = "__Host-nexora_csrf=t; Secure; Path=/";
});
afterEach(() => vi.unstubAllGlobals());

const GRAPH = {
  nodes: [
    { id: "n1", kind: "asset", label: "pve1", asset_type: "pve_node", status: "active", vlans: [] },
    { id: "g1", kind: "asset", label: "web01", asset_type: "lxc", status: "active", vlans: [10] },
    { id: "s1", kind: "asset", label: "sw-keller", asset_type: "switch", status: "active", vlans: [10] },
    { id: "net:x", kind: "network", label: "Server (192.168.10.0/24)", asset_type: "network", status: "active", vlans: [10] },
  ],
  edges: [
    { id: "host:n1:g1", source: "n1", target: "g1", kind: "host", label: "vmbr0 · VLAN 10", manual_id: null },
    { id: "lldp:n1:s1", source: "n1", target: "s1", kind: "lldp", label: "Gi1/0/1 ↔ enp1s0", manual_id: null },
    { id: "network:g1:net:x", source: "g1", target: "net:x", kind: "network", label: "192.168.10.40", manual_id: null },
  ],
};

describe("Menü", () => {
  it("ordnet Unterseiten ihrem Bereich zu", () => {
    expect(sectionFor("/")?.label).toBe("Übersicht");
    expect(sectionFor("/snmp")?.label).toBe("Discovery");
    expect(sectionFor("/discovery/freigabe")?.label).toBe("Discovery");
    expect(sectionFor("/assets/a1")?.label).toBe("Inventar");
    expect(sectionFor("/jobs/j1")?.label).toBe("Verwaltung");
    expect(sectionFor("/system")?.label).toBe("Verwaltung");
    expect(sectionFor("/konto")).toBeNull();
  });

  it("führt SNMP und Scan als Reiter unter Quellen", () => {
    const discovery = SECTIONS.find((s) => s.label === "Discovery");
    const quellen = discovery?.items.find((i) => i.label === "Quellen");
    expect(discovery?.items.map((i) => i.label)).toEqual(["Quellen", "Freigabe", "Clients", "SSH"]);
    expect(quellen && itemActive(quellen, "/snmp")).toBe(true);
    expect(quellen && itemActive(quellen, "/scan")).toBe(true);
    expect(quellen && itemActive(quellen, "/discovery/neu")).toBe(true);
    expect(quellen && itemActive(quellen, "/discovery/freigabe")).toBe(false);
    expect(SECTIONS.find((s) => s.label === "Verwaltung")?.items[0]?.label).toBe("System");
  });
});

describe("Topologie-Anordnung", () => {
  it("stellt Gäste untereinander unter den Host und Geräte unter ihren Switch", () => {
    const nodes = [
      { id: "fw", kind: "asset" as const, asset_type: "firewall", label: "opnsense" },
      { id: "sw", kind: "asset" as const, asset_type: "switch", label: "sw-core" },
      { id: "pve", kind: "asset" as const, asset_type: "pve_node", label: "pve1" },
      { id: "nas", kind: "asset" as const, asset_type: "nas", label: "nas" },
      { id: "b", kind: "asset" as const, asset_type: "lxc", label: "b-ct" },
      { id: "a", kind: "asset" as const, asset_type: "vm", label: "a-vm" },
    ];
    const edges = [
      { source: "sw", target: "fw", kind: "lldp" },
      { source: "sw", target: "pve", kind: "lldp" },
      { source: "sw", target: "nas", kind: "fdb" },
      { source: "pve", target: "b", kind: "host" },
      { source: "pve", target: "a", kind: "host" },
    ];
    const pos = computeLayout(nodes, edges);
    expect(pos.fw?.y).toBe(0);
    expect(pos.sw?.y).toBe(LEVEL);
    expect(pos.pve?.y).toBe(2 * LEVEL);
    // Gäste alphabetisch untereinander, eingerückt unter dem Host
    expect(pos.a?.x).toBe((pos.pve?.x ?? 0) + GUEST_INDENT);
    expect(pos.b?.x).toBe(pos.a?.x);
    expect((pos.b?.y ?? 0) > (pos.a?.y ?? 0)).toBe(true);
    // Switch über der Mitte seiner Geräte
    expect(pos.sw?.x).toBe(((pos.pve?.x ?? 0) + (pos.nas?.x ?? 0)) / 2);
  });

  it("setzt verschachtelte Gäste als Baum: erst Blätter, dann Gäste mit Kindern", () => {
    const n = (id: string, asset_type: string) => ({ id, kind: "asset" as const, asset_type, label: id });
    const nodes = [
      n("HOST01", "pve_node"), n("opnsense", "firewall"), n("nexora", "lxc"), n("PBS01", "pbs"),
      n("cloud01", "lxc"), n("dev01", "lxc"), n("dms01", "lxc"), n("dns02", "lxc"),
      n("Switch", "switch"), n("AP01", "access_point"),
    ];
    const edges = [
      ...["opnsense", "nexora", "PBS01"].map((t) => ({ source: "HOST01", target: t, kind: "host" })),
      ...["cloud01", "dev01", "dms01", "dns02"].map((t) => ({ source: "opnsense", target: t, kind: "host" })),
      { source: "Switch", target: "AP01", kind: "connected" },
    ];
    const pos = computeLayout(nodes, edges);
    const y = (id: string) => pos[id]?.y ?? 0;
    const x = (id: string) => pos[id]?.x ?? 0;
    // opnsense steht unter nexora und PBS01, obwohl alphabetisch dazwischen
    expect(y("nexora")).toBeLessThan(y("PBS01"));
    expect(y("PBS01")).toBeLessThan(y("opnsense"));
    // Kinder der opnsense direkt darunter, weiter eingerückt, nach ihr
    for (const c of ["cloud01", "dev01", "dms01", "dns02"]) {
      expect(x(c)).toBe(x("opnsense") + GUEST_INDENT);
      expect(y(c)).toBeGreaterThan(y("opnsense"));
    }
    // Keine Kollision: alle Positionen verschieden
    const keys = Object.values(pos).map((p) => `${p.x}:${p.y}`);
    expect(new Set(keys).size).toBe(keys.length);
    // Kein fremder Knoten liegt auf dem Strang der opnsense (x der opnsense, unterhalb von ihr)
    const trunk = Object.entries(pos).filter(([id, p]) => id !== "opnsense" && p.x === x("opnsense") && p.y > y("opnsense"));
    expect(trunk).toEqual([]);
    // „Verbunden mit“ zwischen Geräten derselben Ebene: nebeneinander, ohne Überlappung
    expect(y("AP01")).toBe(y("Switch"));
    expect(x("AP01")).not.toBe(x("Switch"));
  });
});

describe("Topologie", () => {
  it("zeigt Verbindungen als Liste und filtert nach Art und VLAN", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /topology": { status: 200, body: GRAPH },
      "GET /topology/edges": { status: 200, body: [] },
    });
    const user = userEvent.setup();
    renderAt("/topologie");
    // jsdom hat kein Canvas: die Seite fällt auf die Listenansicht zurück
    const list = await screen.findByRole("region", { name: "Verbindungen" }).catch(() => null);
    const scope = list ?? document.body;
    expect(await within(scope as HTMLElement).findByText("vmbr0 · VLAN 10")).toBeInTheDocument();
    expect(screen.getByText("Gi1/0/1 ↔ enp1s0")).toBeInTheDocument();
    expect(screen.queryByText("192.168.10.40")).not.toBeInTheDocument();
    expect(screen.getByText("3 Knoten, 2 Verbindungen. Ein Klick auf einen Knoten zeigt Details.")).toBeInTheDocument();

    await user.click(screen.getByLabelText("LLDP"));
    expect(screen.queryByText("Gi1/0/1 ↔ enp1s0")).not.toBeInTheDocument();
    await user.click(screen.getByLabelText("Netze"));
    expect(await screen.findByText("192.168.10.40")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("VLAN"), "10");
    expect(screen.queryByText("vmbr0 · VLAN 10")).not.toBeInTheDocument();
    // Read-only darf keine Verbindungen anlegen
    expect(screen.queryByRole("button", { name: "Verbinden" })).not.toBeInTheDocument();
  });

  it("legt eine manuelle Verbindung an und entfernt sie", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /topology": { status: 200, body: GRAPH },
      "GET /topology/edges": { status: 200, body: [{ id: "e1", source_asset_id: "s1", source_name: "sw-keller", target_asset_id: "n1", target_name: "pve1", label: "Port 8" }] },
      "GET /assets": { status: 200, body: { items: [{ id: "s1", name: "sw-keller" }, { id: "n1", name: "pve1" }], total: 2 } },
      "POST /topology/edges": { status: 201, body: {} },
      "DELETE /topology/edges/e1": { status: 204, body: null },
    });
    const user = userEvent.setup();
    renderAt("/topologie");
    await screen.findAllByRole("option", { name: "pve1" });
    await user.selectOptions(screen.getByLabelText("Von"), "s1");
    await user.selectOptions(screen.getByLabelText("Nach"), "n1");
    await user.type(screen.getByLabelText("Beschriftung"), "Kabel blau");
    await user.click(screen.getByRole("button", { name: "Verbinden" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST")?.body).toEqual({ source_asset_id: "s1", target_asset_id: "n1", label: "Kabel blau" }),
    );
    await user.click(screen.getByRole("button", { name: "Entfernen" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/topology/edges/e1")).toBe(true));
  });
});

describe("Netzwerkscan", () => {
  it("startet einen Scan mit eigenen Ports", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /networks": { status: 200, body: [{ id: "x", name: "Server", cidr: "192.168.10.0/24" }] },
      "POST /scan": { status: 202, body: { job_id: "j1" } },
      "GET /jobs/j1": { status: 404, body: { status: 404, code: "not_found", title: "x" } },
    });
    const user = userEvent.setup();
    renderAt("/scan");
    await screen.findByRole("option", { name: "Server (192.168.10.0/24)" });
    await user.selectOptions(screen.getByLabelText("Netz aus dem Bestand"), "192.168.10.0/24");
    expect(screen.getByLabelText("Netzbereich")).toHaveValue("192.168.10.0/24");
    await user.type(screen.getByLabelText("Ports"), "22, 80;443");
    await user.click(screen.getByRole("button", { name: "Scan starten" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST")?.body).toEqual({ cidr: "192.168.10.0/24", ports: [22, 80, 443] }),
    );
  });

  it("bleibt während des Scans auf der Seite und springt danach zu den neuen Geräten", async () => {
    let polls = 0;
    const job = { id: "j2", kind: "scan.network", label: "Netzwerkscan", progress: 40, error: null, result: null, created_at: "2026-12-17T10:00:00Z", started_at: "2026-12-17T10:00:00Z" };
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /networks": { status: 200, body: [] },
      "POST /scan": { status: 202, body: { job_id: "j2" } },
      "GET /jobs/j2": () => ({ status: 200, body: { job: { ...job, status: ++polls > 1 ? "succeeded" : "running" }, logs: [] } }),
      "GET /network-clients": {
        status: 200,
        body: [
          { id: "c1", mac: null, address: "192.168.10.77", hostname: "neues-geraet", vendor: null, interface: null, seen_via: "scan", open_ports: [22], asset_id: null, ignored: false, first_seen_at: "2026-12-17T10:00:30Z", last_seen_at: "2026-12-17T10:00:30Z" },
          { id: "c2", mac: null, address: "192.168.10.5", hostname: "alt", vendor: null, interface: null, seen_via: "arp", open_ports: [], asset_id: null, ignored: false, first_seen_at: "2026-12-01T10:00:00Z", last_seen_at: "2026-12-17T10:00:40Z" },
          { id: "c3", mac: null, address: "192.168.10.9", hostname: "weg", vendor: null, interface: null, seen_via: "arp", open_ports: [], asset_id: null, ignored: false, first_seen_at: "2026-12-01T10:00:00Z", last_seen_at: "2026-12-02T10:00:00Z" },
        ],
      },
    });
    const user = userEvent.setup();
    renderAt("/scan");
    await user.type(await screen.findByLabelText("Netzbereich"), "192.168.10.0/24");
    await user.click(screen.getByRole("button", { name: "Scan starten" }));
    expect(await screen.findByText(/Scan läuft \(40 %\)/)).toBeInTheDocument();
    await waitFor(() => expect(window.location.pathname).toBe("/clients"), { timeout: 5000 });
    expect(await screen.findByText(/2 Gerät\(e\) erreichbar, davon 1 neu/)).toBeInTheDocument();
    expect(screen.getByText("neues-geraet").closest("li")).toHaveTextContent("neu");
    expect(screen.queryByText("weg")).not.toBeInTheDocument();
  });

  it("zeigt Read-only nur den Hinweis", async () => {
    mockApi({ "GET /auth/me": { status: 200, body: READER }, "GET /networks": { status: 200, body: [] } });
    renderAt("/scan");
    expect(await screen.findByText("Einen Scan starten können nur Administratoren.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Scan starten" })).not.toBeInTheDocument();
  });
});
