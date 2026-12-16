import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { createQueryClient } from "../App";
import { sectionFor } from "../components/Layout";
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
    expect(sectionFor("/").label).toBe("Übersicht");
    expect(sectionFor("/snmp").label).toBe("Discovery");
    expect(sectionFor("/discovery/freigabe").label).toBe("Discovery");
    expect(sectionFor("/assets/a1").label).toBe("Inventar");
    expect(sectionFor("/jobs/j1").label).toBe("Verwaltung");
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
    expect(screen.getByText("3 Knoten, 2 Verbindungen. Ein Klick auf einen Knoten öffnet das Asset.")).toBeInTheDocument();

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

  it("zeigt Read-only nur den Hinweis", async () => {
    mockApi({ "GET /auth/me": { status: 200, body: READER }, "GET /networks": { status: 200, body: [] } });
    renderAt("/scan");
    expect(await screen.findByText("Einen Scan starten können nur Administratoren.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Scan starten" })).not.toBeInTheDocument();
  });
});
