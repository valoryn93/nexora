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

const identity = { public_key: "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleKeyExampleKeyExampleKey nexora", fingerprint: "SHA256:abcDEF123", created_at: "2026-12-16T06:00:00Z" };

const target = (id: string, name: string, extra: Record<string, unknown> = {}) => ({
  asset: { id, name, asset_type: "lxc" }, enabled: false, configured: false, address: null,
  effective_address: "192.168.10.20", port: 22, username: "nexora-ro", host_key_fingerprint: null,
  pending_fingerprint: null, last_run_at: null, last_status: null, last_message: null, version: 0, ...extra,
});

const asset = {
  id: "a1", name: "web01", asset_type: "lxc", status: "active", parent_id: null, hostname: "web01.lan", description: null,
  location: null, manufacturer: null, model: null, serial_number: null, tags: [], source: "discovery", locked_fields: [],
  last_seen_at: null, created_at: "2026-12-16T06:00:00Z", updated_at: "2026-12-16T06:00:00Z", version: 1,
};
const fact = (key: string, value: unknown) => ({ key, value, source: "discovery", collected_at: "2026-12-16T06:00:00Z" });
const detail = {
  asset, parent: null, children: [], interfaces: [], addresses: [],
  network: {
    primary_address: "192.168.10.20", interface: "eth0", network: { id: "n1", name: "LAN", cidr: "192.168.10.0/24" },
    subnet: "192.168.10.0/24", subnet_mask: "255.255.255.0", prefix_length: 24, gateway: "192.168.10.1", gateway_source: "system", dns_servers: ["192.168.10.53", "1.1.1.1"], dns_source: "network",
  },
  facts: [
    fact("system.os_name", "Debian GNU/Linux 13 (trixie)"),
    fact("system.kernel", "6.12.48+deb13-amd64"),
    fact("system.packages_count", 412),
    fact("system.upgradable_count", 3),
    fact("system.security_updates", 2),
    fact("system.services", [
      { name: "nginx.service", active: "active", sub: "running", enabled: "enabled", description: "Webserver" },
      { name: "backup.service", active: "failed", sub: "failed", enabled: "disabled", description: "Sicherung" },
      { name: "alt.service", active: "inactive", sub: "dead", enabled: "disabled", description: "Alt" },
    ]),
    fact("system.ports", [{ proto: "tcp", address: "0.0.0.0", port: 80, process: "nginx" }]),
    fact("docker.containers", [{ name: "web", image: "nginx:1.27", state: "running", status: "Up 2 hours", ports: "", compose_project: "shop", compose_service: "web" }]),
  ],
};

describe("SSH-Seite", () => {
  it("erzeugt den Schlüssel und zeigt das Setup-Skript", async () => {
    let created = false;
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /ssh/identity": () => ({ status: 200, body: created ? identity : null }),
      "POST /ssh/identity": () => { created = true; return { status: 200, body: identity }; },
      "GET /ssh/setup": () => ({ status: 200, body: { source: created ? "192.168.10.30" : null, default_source: "192.168.10.30", script: created ? "#!/bin/sh\nSOURCE='192.168.10.30'\n" : null, helper: "", token: created ? "a".repeat(64) : null, script_sha256: created ? "b".repeat(64) : null } }),
      "GET /ssh/settings": { status: 200, body: { interval_minutes: 60, last_enqueued_at: null } },
      "GET /ssh/targets": { status: 200, body: [] },
    });
    const user = userEvent.setup();
    renderAt("/ssh");
    await user.click(await screen.findByRole("button", { name: "Schlüssel erzeugen" }));
    expect(await screen.findByText("SHA256:abcDEF123")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST" && c.path === "/ssh/identity")).toBe(true);
    expect(await screen.findByRole("button", { name: "Skript herunterladen" })).toBeInTheDocument();
    expect(screen.getByText(/Vom Installer: 192.168.10.30/)).toBeInTheDocument();

    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    const command = screen.getByLabelText("Befehl für das Zielsystem");
    expect(command.textContent).toContain(`/api/v1/ssh/setup.sh?source=192.168.10.30&token=${"a".repeat(64)}`);
    expect(command.textContent).toContain(`echo '${"b".repeat(64)}  '"$f" | sha256sum -c - && sh "$f"`);
    await user.click(screen.getByRole("button", { name: "Befehl kopieren" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith(command.textContent));
  });

  it("schaltet mehrere Ziele ein und bestätigt Hostkeys gesammelt", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /ssh/identity": { status: 200, body: identity },
      "GET /ssh/setup": { status: 200, body: { source: null, default_source: null, script: null, helper: "" } },
      "GET /ssh/settings": { status: 200, body: { interval_minutes: 60, last_enqueued_at: null } },
      "GET /ssh/targets": {
        status: 200,
        body: [
          target("a1", "web01"),
          target("a2", "dns01"),
          target("a3", "pbs", { enabled: true, configured: true, last_status: "hostkey", pending_fingerprint: "SHA256:neu" }),
        ],
      },
      "POST /ssh/targets/enable": { status: 200, body: [] },
      "POST /ssh/hostkeys/confirm": { status: 200, body: [{ asset_id: "a3", ok: true, error: null }] },
    });
    const user = userEvent.setup();
    renderAt("/ssh");
    await user.click(await screen.findByLabelText("web01 auswählen"));
    await user.click(screen.getByLabelText("dns01 auswählen"));
    await user.click(screen.getByRole("button", { name: "Einschalten (2)" }));
    expect(await screen.findByText("2 Ziel(e) eingeschaltet.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/ssh/targets/enable")?.body).toEqual({ asset_ids: ["a1", "a2"], enabled: true });

    await user.click(screen.getByRole("button", { name: "Hostkey offen" }));
    expect(screen.queryByText("web01")).not.toBeInTheDocument();
    await user.click(screen.getByLabelText("pbs auswählen"));
    await user.click(screen.getByRole("button", { name: "Hostkeys bestätigen" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("pbs: SHA256:neu")).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: "Bestätigen" }));
    expect(await screen.findByText("1 Hostkey(s) bestätigt.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/ssh/hostkeys/confirm")?.body).toEqual({ items: [{ asset_id: "a3", fingerprint: "SHA256:neu" }] });
  });

  it("zeigt Read-only keine Steuerelemente", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /ssh/identity": { status: 200, body: identity },
      "GET /ssh/settings": { status: 200, body: { interval_minutes: 60, last_enqueued_at: null } },
      "GET /ssh/targets": { status: 200, body: [target("a1", "web01")] },
    });
    renderAt("/ssh");
    expect(await screen.findByText("web01")).toBeInTheDocument();
    expect(screen.queryByLabelText("web01 auswählen")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Schlüssel wechseln" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Skript herunterladen" })).not.toBeInTheDocument();
  });
});

describe("Asset: Netzwerk und System", () => {
  it("zeigt Netzwerkdaten mit Herkunft in der Übersicht", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /assets/a1": { status: 200, body: detail },
    });
    renderAt("/assets/a1");
    const card = (await screen.findByRole("heading", { name: "Netzwerk" })).closest("section") as HTMLElement;
    expect(within(card).getByText("192.168.10.20")).toBeInTheDocument();
    expect(within(card).getByText("255.255.255.0")).toBeInTheDocument();
    expect(within(card).queryByText("192.168.10.20/24")).not.toBeInTheDocument();
    expect(within(card).getByRole("link", { name: "LAN" })).toHaveAttribute("href", "/netze/n1");
    expect(within(card).getByText("192.168.10.1")).toBeInTheDocument();
    expect(within(card).getByText("(vom System)")).toBeInTheDocument();
    expect(within(card).getByText("192.168.10.53, 1.1.1.1")).toBeInTheDocument();
    expect(within(card).getByText("(aus dem Netz)")).toBeInTheDocument();
  });

  it("zeigt System, Pakete, Dienste und Container", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets/a1": { status: 200, body: detail },
      "GET /assets/a1/packages": { status: 200, body: [{ name: "openssl", arch: "amd64", version: "3.5.1-1", upgradable_to: "3.5.1-1+deb13u1", upgrade_origin: "stable-security", security: true }] },
      "GET /assets/a1/ssh": { status: 200, body: target("a1", "web01", { enabled: true, configured: true, last_status: "succeeded", host_key_fingerprint: "SHA256:alt" }) },
    });
    const user = userEvent.setup();
    renderAt("/assets/a1");
    await user.click(await screen.findByRole("tab", { name: "Systemdaten" }));
    expect(screen.getByText("Debian GNU/Linux 13 (trixie)")).toBeInTheDocument();
    expect(screen.getByText("2 Sicherheit")).toBeInTheDocument();
    expect(screen.getByText(/Fehlgeschlagene Dienste: backup.service/)).toBeInTheDocument();
    expect(screen.queryByText("alt.service")).not.toBeInTheDocument();
    await user.click(screen.getByLabelText("Auch inaktive"));
    expect(screen.getByText("alt.service")).toBeInTheDocument();
    expect(await screen.findByText("openssl")).toBeInTheDocument();
    expect(screen.getByText(/nginx:1.27 · Compose: shop/)).toBeInTheDocument();
    expect(await screen.findByText("nexora-ro@192.168.10.20:22")).toBeInTheDocument();
    await waitFor(() => expect(calls.some((c) => c.path === "/assets/a1/packages")).toBe(true));
  });

  it("zeigt keine Beispielwerte in leeren Feldern", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets/a1": { status: 200, body: { ...detail, interfaces: [{ id: "i1", name: "eth0", mac: null, mtu: null, vlan_ids: [], bridge: null, description: null, source: "manual" }] } },
      "GET /assets": { status: 200, body: { items: [asset], next_cursor: null } },
    });
    const user = userEvent.setup();
    renderAt("/assets/a1");
    await screen.findByLabelText("IP-Adresse für eth0");
    // Nur die globale Suche im Kopf trägt einen Platzhalter
    expect(document.querySelectorAll("main input[placeholder]")).toHaveLength(0);
    await user.click(screen.getByRole("tab", { name: "Systemdaten" }));
    await user.click(screen.getByRole("button", { name: /Alle Eigenschaften anzeigen/ }));
    expect(document.querySelectorAll("main input[placeholder]")).toHaveLength(0);
  });
});

describe("Freigabeliste: Mehrfachauswahl", () => {
  const candidate = (id: string, name: string) => ({
    id, source_id: "s1", source_name: "pve1", external_key: `pve:pve1:lxc:${id}`, asset_type: "lxc", name, status: "pending",
    hostname: null, addresses: [], macs: [], facts: {}, suggested_asset: null, suggestion_reason: null,
    first_seen_at: "2026-12-16T06:00:00Z", last_seen_at: "2026-12-16T06:00:00Z",
  });

  it("wählt eindeutige Funde vor und übernimmt die Auswahl", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /discovery/candidates": { status: 200, body: [candidate("c1", "eins"), candidate("c2", "zwei"), candidate("c3", "drei")] },
      "POST /discovery/candidates/bulk": (body) => {
        const ids = (body as { ids: string[] }).ids;
        return { status: 200, body: ids.map((id) => ({ id, name: id, ok: id !== "c3", asset_id: null, error: id === "c3" ? "Konflikt" : null })) };
      },
    });
    const user = userEvent.setup();
    renderAt("/discovery/freigabe");
    // Alle eindeutigen sind vorausgewählt; „drei“ abwählen
    expect(await screen.findByRole("button", { name: "Ausgewählte übernehmen (3)" })).toBeEnabled();
    await user.click(screen.getByLabelText("drei auswählen"));
    await user.click(screen.getByRole("button", { name: "Ausgewählte übernehmen (2)" }));
    expect(await screen.findByText("2 Fund(e) übernommen.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/discovery/candidates/bulk")?.body).toEqual({ action: "accept", ids: ["c1", "c2"] });

    await user.click(screen.getByRole("button", { name: "Auswahl aufheben" }));
    await user.click(screen.getByLabelText("drei auswählen"));
    await user.click(screen.getByRole("button", { name: "Ausgewählte übernehmen (1)" }));
    expect(await screen.findByText(/0 übernommen, 1 fehlgeschlagen: c3: Konflikt/)).toBeInTheDocument();
  });
});
