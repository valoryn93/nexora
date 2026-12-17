import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { createQueryClient } from "../App";
import { safeHref } from "../api/docs";
import { ADMIN, READER, mockApi, problem } from "../test/mockApi";

function renderAt(path: string) {
  window.history.pushState({}, "", path);
  return render(<App client={createQueryClient()} />);
}

beforeEach(() => {
  document.cookie = "__Host-nexora_csrf=t; Secure; Path=/";
});
afterEach(() => vi.unstubAllGlobals());

const asset = {
  id: "a1", name: "nas", asset_type: "nas", status: "active", parent_id: null, hostname: null, description: null,
  location: null, manufacturer: null, model: null, serial_number: null, tags: [], source: "manual", locked_fields: [],
  last_seen_at: null, created_at: "2026-12-16T06:00:00Z", updated_at: "2026-12-16T06:00:00Z", version: 1,
};
const detail = (extra: Record<string, unknown> = {}, facts: unknown[] = []) => ({
  asset: { ...asset, ...extra }, parent: null, children: [], interfaces: [], addresses: [], facts,
  network: { primary_address: null, interface: null, network: null, subnet: null, gateway: null, gateway_source: null, dns_servers: [], dns_source: null },
});

describe("Hilfsfunktionen", () => {
  it("lässt nur http(s)-Links zu", () => {
    expect(safeHref("https://cloud.lan")).toBe("https://cloud.lan/");
    expect(safeHref("javascript:alert(1)")).toBeNull();
    expect(safeHref("ssh://root@fw")).toBeNull();
    expect(safeHref("kaputt")).toBeNull();
  });
});

describe("Dokumentation", () => {
  it("zeigt Markdown ohne HTML und unsichere Links und speichert Änderungen", async () => {
    const content = "# Aufbau\n\n**RAID 1**\n\n<script>alert(1)</script>\n\n[böse](javascript:alert(1)) [gut](https://nas.lan)";
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets/a1": { status: 200, body: detail() },
      "GET /assets/a1/doc": { status: 200, body: { content, updated_at: "2026-12-16T06:00:00Z", version: 2 } },
      "PUT /assets/a1/doc": { status: 200, body: { content: "neu", updated_at: null, version: 3 } },
    });
    const user = userEvent.setup();
    renderAt("/assets/a1");
    await user.click(await screen.findByRole("tab", { name: "Dokumentation" }));
    expect(await screen.findByRole("heading", { name: "Aufbau" })).toBeInTheDocument();
    expect(screen.getByText("RAID 1").tagName).toBe("STRONG");
    expect(document.querySelector("script")).toBeNull();
    expect(screen.getByText("böse").getAttribute("href") ?? "").toBe("");
    expect(screen.getByRole("link", { name: "gut" })).toHaveAttribute("rel", "noopener noreferrer");

    await user.click(screen.getByRole("button", { name: "Bearbeiten" }));
    const text = screen.getByLabelText("Text (Markdown)");
    await user.clear(text);
    await user.type(text, "neu");
    await user.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => {
      const call = calls.find((c) => c.method === "PUT");
      expect(call?.body).toEqual({ content: "neu" });
      expect(call?.headers["If-Match"]).toBe('"2"');
    });
  });

  it("zeigt Read-only keinen Bearbeiten-Knopf", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /assets/a1": { status: 200, body: detail() },
      "GET /assets/a1/doc": { status: 200, body: { content: "", updated_at: null, version: 0 } },
    });
    const user = userEvent.setup();
    renderAt("/assets/a1");
    await user.click(await screen.findByRole("tab", { name: "Dokumentation" }));
    expect(await screen.findByText("Noch keine Dokumentation.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Bearbeiten" })).not.toBeInTheDocument();
  });
});

describe("Dienste und Zugänge", () => {
  it("legt Dienst und Zugang am Asset an und zeigt die Ablehnung von Passwörtern", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets/a1": { status: 200, body: detail() },
      "GET /services": { status: 200, body: [] },
      "GET /access-refs": { status: 200, body: [] },
      "POST /services": { status: 201, body: {} },
      "POST /access-refs": problem(422, "validation_failed", "Passwörter bitte nur im Feld „Passwort“ eintragen."),
    });
    const user = userEvent.setup();
    renderAt("/assets/a1");
    await user.click(await screen.findByRole("tab", { name: "Dienste & Zugänge" }));
    await user.click(await screen.findByRole("button", { name: "Dienst hinzufügen" }));
    const form = screen.getByRole("form", { name: "Dienst" });
    await user.type(within(form).getByLabelText("Name"), "Nextcloud");
    await user.type(within(form).getByLabelText("Adresse"), "https://cloud.lan");
    await user.type(within(form).getByLabelText("Port"), "443");
    await user.selectOptions(within(form).getByLabelText("Protokoll"), "https");
    await user.click(within(form).getByRole("button", { name: "Speichern" }));
    await waitFor(() =>
      expect(calls.find((c) => c.method === "POST" && c.path === "/services")?.body).toEqual({
        name: "Nextcloud", url: "https://cloud.lan", port: 443, protocol: "https", description: null, asset_id: "a1",
      }),
    );

    await user.click(screen.getByRole("button", { name: "Zugang hinzufügen" }));
    const access = screen.getByRole("form", { name: "Zugang" });
    expect(within(access).getByLabelText("Passwort")).toHaveAttribute("type", "password");
    await user.type(within(access).getByLabelText("Name"), "Web-Oberfläche");
    await user.type(within(access).getByLabelText("Notizen"), "Passwort: geheim");
    await user.click(within(access).getByRole("button", { name: "Speichern" }));
    expect(await screen.findByText(/nur im Feld „Passwort“/)).toBeInTheDocument();
  });

  it("listet alle Dienste mit Verweis auf das Asset", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /services": {
        status: 200,
        body: [{ id: "s1", asset: { id: "a1", name: "nas", asset_type: "nas" }, name: "SMB", url: null, port: 445, protocol: "tcp", description: "Freigaben", version: 1 }],
      },
    });
    renderAt("/dienste");
    expect(await screen.findByText("SMB")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "nas" })).toHaveAttribute("href", "/assets/a1");
    expect(screen.queryByRole("button", { name: "Dienst hinzufügen" })).not.toBeInTheDocument();
  });
});

describe("Home Assistant", () => {
  it("zeigt Version, Geräte und durchsuchbare Entitäten", async () => {
    const facts = [
      ["ha.version", "2026.12.1"], ["ha.location_name", "Zuhause"], ["ha.entity_count", 2], ["ha.unavailable_entities", 1],
      ["ha.device_count", 1], ["ha.areas", ["Küche"]], ["ha.integrations", ["hue", "mqtt"]],
      ["ha.devices", [{ name: "Hue Bridge", manufacturer: "Signify", model: "BSB002", area: "Küche", entities: 3 }]],
      ["ha.entities", [
        { entity_id: "light.kueche", name: "Küche Licht", domain: "light", state: "on" },
        { entity_id: "sensor.keller", name: null, domain: "sensor", state: "unavailable" },
      ]],
    ].map(([key, value]) => ({ key, value, source: "discovery", collected_at: "2026-12-16T06:00:00Z" }));
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /assets/a1": { status: 200, body: detail({ asset_type: "home_assistant", name: "Home Assistant" }, facts) },
      "GET /assets/a1/snmp-links": { status: 200, body: [] },
      "GET /assets/a1/links": { status: 200, body: [] },
      "GET /snmp/targets/a1": { status: 404, body: { status: 404, code: "not_found", title: "x" } },
    });
    const user = userEvent.setup();
    renderAt("/assets/a1");
    await user.click(await screen.findByRole("tab", { name: "Systemdaten" }));
    expect(await screen.findByText("2026.12.1")).toBeInTheDocument();
    expect(screen.getByText("1 nicht verfügbar")).toBeInTheDocument();
    expect(screen.getByText("Hue Bridge")).toBeInTheDocument();
    await user.type(screen.getByLabelText("Suchen"), "keller");
    expect(screen.queryByText("light.kueche")).not.toBeInTheDocument();
    expect(screen.getByText("sensor.keller")).toBeInTheDocument();
  });

  it("warnt bei unverschlüsselter Quelle und überspringt die Zertifikatsprüfung", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "POST /discovery/sources": { status: 201, body: {} },
      "GET /discovery/sources": { status: 200, body: [] },
    });
    const user = userEvent.setup();
    renderAt("/discovery/neu");
    await user.selectOptions(await screen.findByLabelText("Art"), "homeassistant");
    await user.type(screen.getByLabelText("Name"), "ha");
    await user.type(screen.getByLabelText(/^Adresse/), "http://ha.lan:8123");
    expect(screen.getByText(/Das Token wird im Klartext übertragen/)).toBeInTheDocument();
    // Ohne TLS überspringt der Assistent den Zertifikatsschritt
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.getByLabelText("Bezeichnung")).toHaveValue("nexora");
    await user.type(screen.getByLabelText("Langlebiges Zugangstoken"), "a.b.c");
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.getByText("keins (HTTP)")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Anlegen und abfragen" }));
    await waitFor(() => {
      const body = calls.find((c) => c.method === "POST")?.body as Record<string, unknown> | undefined;
      expect(body?.tls_mode).toBe("none");
      expect(body?.tls_fingerprint).toBeNull();
      expect(body?.kind).toBe("homeassistant");
    });
  });
});

describe("Übersicht", () => {
  it("zeigt Hinweise mit Verweis auf das Asset", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /warnings": {
        status: 200,
        body: [{ code: "pbs_same_host", severity: "critical", message: "Der Backup-Server läuft auf pve1.", asset_id: "p1", asset_name: "pbs" }],
      },
    });
    renderAt("/");
    expect(await screen.findByText("Hinweise (1)")).toBeInTheDocument();
    expect(screen.getByText("Kritisch")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "pbs" })).toHaveAttribute("href", "/assets/p1");
  });
});

describe("Passwörter in Zugängen", () => {
  const entry = {
    id: "r1", asset: null, name: "Proxmox root", username: "root", url: null, storage_location: null, notes: null,
    has_password: true, version: 1,
  };

  it("kopiert das Passwort mit Recht in die Zwischenablage", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: { ...READER, can_reveal_secrets: true } },
      "GET /access-refs": { status: 200, body: [entry] },
      "POST /access-refs/r1/reveal": { status: 200, body: { password: "S3hr-geheim!" } },
    });
    const user = userEvent.setup();
    // nach userEvent.setup(), das eine eigene Zwischenablage einrichtet
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderAt("/zugaenge");
    expect(screen.queryByText("S3hr-geheim!")).not.toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Passwort von Proxmox root kopieren" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("S3hr-geheim!"));
    expect(await screen.findByText("Kopiert ✓")).toBeInTheDocument();
    expect(calls.some((c) => c.method === "POST" && c.path === "/access-refs/r1/reveal")).toBe(true);
    expect(screen.queryByText("S3hr-geheim!")).not.toBeInTheDocument();
  });

  it("zeigt ohne Recht nur, dass ein Passwort hinterlegt ist", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: { ...ADMIN, can_reveal_secrets: false } },
      "GET /access-refs": { status: 200, body: [entry] },
    });
    renderAt("/zugaenge");
    expect(await screen.findByText("verschlüsselt hinterlegt")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Passwort von/ })).not.toBeInTheDocument();
  });

  it("sendet beim Bearbeiten ein leeres Passwort nicht mit und kann es entfernen", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /access-refs": { status: 200, body: [entry] },
      "GET /assets": { status: 200, body: { items: [], total: 0 } },
      "PATCH /access-refs/r1": { status: 200, body: entry },
    });
    const user = userEvent.setup();
    renderAt("/zugaenge");
    await user.click(await screen.findByRole("button", { name: "Bearbeiten" }));
    expect(screen.getByText("Hinterlegt – leer lassen, um es zu behalten")).toBeInTheDocument();
    await user.click(screen.getByLabelText("Hinterlegtes Passwort entfernen"));
    await user.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => {
      const body = calls.find((c) => c.method === "PATCH")?.body as Record<string, unknown>;
      expect(body.remove_password).toBe(true);
      expect("password" in body).toBe(false);
    });
  });
});


describe("Globale Suche", () => {
  it("findet Assets, Dienste und Zugänge und springt mit der Eingabetaste", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /system/summary": { status: 200, body: { assets_by_type: {}, networks: 0, workers_online: 1, failed_jobs_24h: 0 } },
      "GET /warnings": { status: 200, body: [] },
      "GET /search": {
        status: 200,
        body: {
          assets: [{ id: "a1", name: "pve01", asset_type: "pve_node", primary_address: "192.168.10.2" }],
          networks: [],
          services: [{ id: "s1", name: "Proxmox-Oberfläche", asset_id: "a1", asset_name: "pve01", url: "https://pve01:8006" }],
          access: [{ id: "z1", name: "root", asset_id: "a1", asset_name: "pve01", username: "root" }],
        },
      },
      "GET /assets/a1": { status: 404, body: { status: 404, code: "not_found", title: "x" } },
    });
    const user = userEvent.setup();
    renderAt("/");
    await screen.findByRole("heading", { name: "Übersicht" });
    await user.keyboard("/");
    const box = screen.getByRole("combobox", { name: "Suche in Nexora" });
    expect(box).toHaveFocus();
    await user.type(box, "pve");
    expect(await screen.findAllByRole("option", { name: /pve01/ })).toHaveLength(3);
    expect(screen.getByRole("option", { name: /Proxmox-Oberfläche/ })).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/search")).toBeTruthy();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(window.location.pathname).toBe("/assets/a1"));
  });
});

describe("Zugang kopieren", () => {
  it("legt einen Zugang bei weiteren Assets an", async () => {
    const ref = { id: "z1", asset: { id: "a1", name: "web01", asset_type: "lxc" }, name: "Admin", username: "root", url: null, storage_location: null, notes: null, has_password: true, version: 1 };
    const listed = (id: string, name: string) => ({
      id, name, asset_type: "lxc", status: "active", parent_id: null, hostname: null, description: null, location: null, manufacturer: null,
      model: null, serial_number: null, tags: [], source: "manual", locked_fields: [], last_seen_at: null, created_at: "2026-12-16T06:00:00Z",
      updated_at: "2026-12-16T06:00:00Z", version: 1,
    });
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /access-refs": { status: 200, body: [ref] },
      "GET /assets": { status: 200, body: { items: [listed("a1", "web01"), listed("a2", "dns01"), listed("a3", "db01")], next_cursor: null } },
      "POST /access-refs/z1/copy": { status: 200, body: { created: 2 } },
    });
    const user = userEvent.setup();
    renderAt("/zugaenge");
    await user.click(await screen.findByRole("button", { name: "Kopieren …" }));
    // Das eigene Asset steht nicht zur Auswahl; vorgefiltert auf denselben Typ
    expect(await screen.findByText("dns01")).toBeInTheDocument();
    expect(screen.getByLabelText("Typ")).toHaveValue("lxc");
    await user.click(screen.getByRole("button", { name: "Alle 2 angezeigten wählen" }));
    await user.click(screen.getByRole("button", { name: "Kopieren (2)" }));
    expect(await screen.findByText(/bei 2 Asset\(s\) angelegt \(Passwort jeweils verschlüsselt mitkopiert\)/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/access-refs/z1/copy")?.body).toEqual({ asset_ids: ["a2", "a3"] });
  });
});
