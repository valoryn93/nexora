import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { createQueryClient } from "../App";
import { ADMIN, READER, mockApi } from "../test/mockApi";

function renderAt(path: string) {
  window.history.pushState({}, "", path);
  return render(<App client={createQueryClient()} />);
}

beforeEach(() => {
  document.cookie = "__Host-nexora_csrf=t; Secure; Path=/";
});
afterEach(() => vi.unstubAllGlobals());

const profile = { id: "p1", name: "Switches v3", snmp_version: "3", username: "nexora", auth_protocol: "SHA-256", priv_protocol: "AES", used_by: 1, version: 1 };
const target = (id: string, name: string, extra: Record<string, unknown> = {}) => ({
  asset: { id, name, asset_type: "switch" }, enabled: false, configured: false, profile_id: null, address: null,
  effective_address: "192.168.10.5", port: 161, read_fdb: true, last_run_at: null, last_status: null, last_message: null, version: 0, ...extra,
});

describe("SNMP-Seite", () => {
  it("legt ein v3-Profil an", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /snmp/profiles": { status: 200, body: [] },
      "GET /snmp/targets": { status: 200, body: [] },
      "GET /snmp/suggestions": { status: 200, body: [] },
      "POST /snmp/profiles": { status: 201, body: profile },
    });
    const user = userEvent.setup();
    renderAt("/snmp");
    await user.click(await screen.findByRole("button", { name: "Profil anlegen" }));
    const form = screen.getByRole("form", { name: "SNMP-Profil" });
    await user.type(within(form).getByLabelText("Name"), "Switches v3");
    await user.type(within(form).getByLabelText("Benutzer"), "nexora");
    await user.type(within(form).getByLabelText("Auth-Schlüssel"), "authpass12345");
    await user.type(within(form).getByLabelText("Privacy-Schlüssel"), "privpass12345");
    await user.click(within(form).getByRole("button", { name: "Anlegen" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST" && c.path === "/snmp/profiles")?.body).toEqual({
        name: "Switches v3", snmp_version: "3", username: "nexora", auth_protocol: "SHA",
        priv_protocol: "AES", auth_key: "authpass12345", priv_key: "privpass12345",
      }),
    );
  });

  it("fügt ein Gerät aus einem LLDP-Vorschlag hinzu", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /snmp/profiles": { status: 200, body: [profile] },
      "GET /snmp/targets": { status: 200, body: [] },
      "GET /snmp/suggestions": { status: 200, body: [{ address: "192.168.10.6", name: "ap-flur", description: null, mac: null, seen_at: [{ asset_id: "s1", asset_name: "sw-keller", port: "Gi1/0/2" }] }] },
      "POST /snmp/probe": { status: 200, body: { sys_name: "ap-flur", sys_descr: "UniFi UAP-AC-Lite", sys_object_id: "1.3.6", suggested_type: "access_point" } },
      "POST /snmp/devices": { status: 201, body: { id: "a9", name: "ap-flur", asset_type: "access_point" } },
      "GET /assets/a9": { status: 404, body: { status: 404, code: "not_found", title: "x" } },
    });
    const user = userEvent.setup();
    renderAt("/snmp");
    expect(await screen.findByText(/an sw-keller Gi1\/0\/2/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Hinzufügen" }));
    expect(screen.getByLabelText("IP-Adresse")).toHaveValue("192.168.10.6");
    await user.click(screen.getByRole("button", { name: "Abfragen" }));
    expect(await screen.findByText("UniFi UAP-AC-Lite")).toBeInTheDocument();
    expect(screen.getByLabelText("Typ")).toHaveValue("access_point");
    await user.click(screen.getByRole("button", { name: "Hinzufügen und abfragen" }));
    await waitFor(() => expect(window.location.pathname).toBe("/assets/a9"));
    expect(calls.find((c) => c.path === "/snmp/devices")?.body).toEqual({
      address: "192.168.10.6", port: 161, profile_id: "p1", name: "ap-flur", asset_type: "access_point",
    });
  });

  it("legt ein v1-Profil nur mit Community an", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /snmp/profiles": { status: 200, body: [] },
      "GET /snmp/targets": { status: 200, body: [] },
      "GET /snmp/suggestions": { status: 200, body: [] },
      "POST /snmp/profiles": { status: 201, body: { ...profile, snmp_version: "1" } },
    });
    const user = userEvent.setup();
    renderAt("/snmp");
    await user.click(await screen.findByRole("button", { name: "Profil anlegen" }));
    const form = screen.getByRole("form", { name: "SNMP-Profil" });
    await user.type(within(form).getByLabelText("Name"), "Drucker");
    await user.selectOptions(within(form).getByLabelText("Version"), "1");
    await user.type(within(form).getByLabelText("Community"), "public");
    await user.click(within(form).getByRole("button", { name: "Anlegen" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST" && c.path === "/snmp/profiles")?.body).toEqual({
        name: "Drucker", snmp_version: "1", community: "public",
      }),
    );
  });

  it("schaltet mehrere Geräte mit Profil ein", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /snmp/profiles": { status: 200, body: [profile] },
      "GET /snmp/targets": { status: 200, body: [target("s1", "sw-keller"), target("s2", "sw-buero")] },
      "GET /snmp/suggestions": { status: 200, body: [] },
      "POST /snmp/targets/enable": { status: 200, body: [] },
    });
    const user = userEvent.setup();
    renderAt("/snmp");
    await user.click(await screen.findByRole("button", { name: "Alle auswählen" }));
    await user.click(screen.getByRole("button", { name: "Einschalten (2)" }));
    expect(await screen.findByText("2 Gerät(e) eingeschaltet.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/snmp/targets/enable")?.body).toEqual({ asset_ids: ["s1", "s2"], enabled: true, profile_id: "p1" });
  });
});

describe("Netzwerk-Clients", () => {
  const client = (id: string, hostname: string | null, extra: Record<string, unknown> = {}) => ({
    id, mac: `aa:bb:cc:00:00:0${id.slice(-1)}`, address: "192.168.20.5", hostname, vendor: "Apple, Inc.", interface: "IoT",
    seen_via: "dhcp-dynamic", open_ports: [], asset_id: null, ignored: false, first_seen_at: "2026-12-16T06:00:00Z", last_seen_at: "2026-12-16T07:00:00Z", ...extra,
  });

  it("übernimmt ausgewählte Geräte mit Typ und ignoriert andere", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /network-clients": { status: 200, body: [client("c1", "iphone-anna"), client("c2", "pi-kamera", { seen_via: "dhcp-static" })] },
      "POST /network-clients/accept": { status: 200, body: [{ id: "c2", ok: true, asset_id: "a1", name: "pi-kamera", error: null }] },
      "POST /network-clients/ignore": { status: 200, body: { changed: 1 } },
    });
    const user = userEvent.setup();
    renderAt("/clients");
    expect(await screen.findByText("DHCP (fest)")).toBeInTheDocument();
    await user.click(screen.getByLabelText("pi-kamera auswählen"));
    await user.selectOptions(screen.getByLabelText("Als Typ"), "iot");
    await user.click(screen.getByRole("button", { name: "Als Asset übernehmen (1)" }));
    expect(await screen.findByText("1 Gerät(e) als IoT-Gerät übernommen.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/network-clients/accept")?.body).toEqual({ ids: ["c2"], asset_type: "iot" });
    await user.click(screen.getByLabelText("iphone-anna auswählen"));
    await user.click(screen.getByRole("button", { name: "Ignorieren" }));
    expect(await screen.findByText("1 Gerät(e) ignoriert.")).toBeInTheDocument();
  });

  it("zeigt Read-only keine Aktionen", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /network-clients": { status: 200, body: [client("c1", "iphone-anna")] },
    });
    renderAt("/clients");
    expect(await screen.findByText("iphone-anna")).toBeInTheDocument();
    expect(screen.queryByLabelText("iphone-anna auswählen")).not.toBeInTheDocument();
  });
});

describe("Asset: Ports und Verbindungen", () => {
  it("zeigt SNMP-Ports und Verbindungen", async () => {
    const asset = {
      id: "s1", name: "sw-keller", asset_type: "switch", status: "active", parent_id: null, hostname: "sw-keller", description: null,
      location: null, manufacturer: null, model: null, serial_number: null, tags: [], source: "manual", locked_fields: ["name"],
      last_seen_at: null, created_at: "2026-12-16T06:00:00Z", updated_at: "2026-12-16T06:00:00Z", version: 1,
    };
    const fact = (key: string, value: unknown) => ({ key, value, source: "discovery", collected_at: "2026-12-16T06:00:00Z" });
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /assets/s1": {
        status: 200,
        body: {
          asset, parent: null, children: [], interfaces: [], addresses: [],
          network: { primary_address: null, interface: null, network: null, subnet: null, gateway: null, gateway_source: null, dns_servers: [], dns_source: null },
          facts: [
            fact("snmp.sys_descr", "TL-SG2008"),
            fact("snmp.uptime_seconds", 90000),
            fact("snmp.vlans", { "10": "Server" }),
            fact("snmp.ports", [
              { name: "Gi1/0/1", alias: "Uplink", admin: "up", oper: "up", speed_mbps: 1000 },
              { name: "Gi1/0/8", alias: null, admin: "up", oper: "down", speed_mbps: null },
            ]),
          ],
        },
      },
      "GET /assets/s1/links": {
        status: 200,
        body: [{ direction: "local", kind: "lldp", port: "Gi1/0/1", peer_asset_id: "p1", peer_name: "pve1", peer_port: "enp1s0", vlan_id: null, last_seen_at: "2026-12-16T06:00:00Z" }],
      },
      "GET /assets/s1/snmp": { status: 200, body: target("s1", "sw-keller", { configured: true, enabled: true, last_status: "succeeded" }) },
      "GET /assets/s1/ssh": { status: 200, body: {} },
    });
    const user = userEvent.setup();
    renderAt("/assets/s1");
    await user.click(await screen.findByRole("tab", { name: "Systemdaten" }));
    expect(screen.getByText("TL-SG2008")).toBeInTheDocument();
    expect(screen.getByText("1 Tage, 1 h")).toBeInTheDocument();
    expect(screen.getByText("10 Server")).toBeInTheDocument();
    expect(screen.getByText("Ports (1 von 2 aktiv)")).toBeInTheDocument();
    expect(screen.queryByText("Gi1/0/8")).not.toBeInTheDocument();
    await user.click(screen.getByLabelText("Alle Ports"));
    expect(screen.getByText("Gi1/0/8")).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "pve1" })).toHaveAttribute("href", "/assets/p1");
    expect(screen.getByText("LLDP")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: "SNMP-Zugang" })).toBeInTheDocument();
  });
});

describe("OPNsense-Quelle", () => {
  it("zeigt API-Key und API-Secret statt Token", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "POST /discovery/probe": { status: 200, body: { base_url: "https://192.168.10.1:443", fingerprint: "AA", subject: "CN=opnsense", issuer: "CN=opnsense", not_before: "2026-01-01T00:00:00Z", not_after: "2028-01-01T00:00:00Z", self_signed: true, trusted_by_system: false, system_error: null } },
    });
    const user = userEvent.setup();
    renderAt("/discovery/neu");
    await user.selectOptions(await screen.findByLabelText("Art"), "opnsense");
    expect(screen.getByText(/Standardport 443/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("Adresse"), "https://192.168.10.1");
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    await user.click(await screen.findByLabelText(/stimmt mit dem Wert auf dem Server überein/));
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.getByLabelText("API-Key")).toHaveValue("");
    expect(screen.getByLabelText("API-Secret")).toBeInTheDocument();
    expect(screen.getByText(/Diagnose: ARP-Tabelle/)).toBeInTheDocument();
  });

  it("weist in der Übersicht auf unbekannte Geräte hin", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /health": { status: 200, body: { status: "ok", database: "ok" } },
      "GET /system/summary": { status: 200, body: { assets_by_type: {}, networks: 0, workers_online: 1, failed_jobs_24h: 0, missing_assets: 0, pending_candidates: 0, failed_sources: 0, unknown_clients: 7 } },
    });
    renderAt("/");
    expect(await screen.findByRole("link", { name: /7 unbekannte\(s\) Gerät\(e\)/ })).toHaveAttribute("href", "/clients");
  });
});
