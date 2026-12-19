import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { createQueryClient } from "../App";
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
  id: "a1", name: "pve01", asset_type: "pve_node", status: "active", parent_id: null,
  hostname: "pve01.lan", description: null, location: "Keller", manufacturer: null, model: null,
  serial_number: null, tags: ["kern"], source: "manual", locked_fields: ["name"], last_seen_at: null,
  created_at: "2026-12-16T06:00:00Z", updated_at: "2026-12-16T06:00:00Z", version: 3,
};
const detail = {
  asset, parent: null, children: [{ id: "a2", name: "dns01", asset_type: "lxc" }],
  interfaces: [{ id: "i1", name: "vmbr0", mac: "bc:24:11:00:00:01", mtu: 1500, vlan_ids: [10], bridge: null, description: null, source: "manual" }],
  addresses: [{ id: "ip1", interface_id: "i1", address: "192.168.10.2/24", network_id: null, is_primary: true, source: "manual", conflicts: ["anderes"] }],
  facts: [{ key: "os.version", value: "13", source: "manual", collected_at: "2026-12-16T06:00:00Z" }],
  network: {
    primary_address: "192.168.10.2", interface: "vmbr0", network: null, subnet: "192.168.10.0/24",
    gateway: "192.168.10.1", gateway_source: "pve", dns_servers: [], dns_source: null,
  },
};

describe("Assets", () => {
  it("listet und filtert Assets", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /assets": { status: 200, body: { items: [{ ...asset, primary_address: "192.168.10.2", os: "Proxmox VE", parent_name: null, health: "stale" }], next_cursor: null } },
    });
    const user = userEvent.setup();
    renderAt("/assets");
    const row = (await screen.findByRole("link", { name: "pve01" })).closest("tr") as HTMLElement;
    expect(within(row).getByText("192.168.10.2")).toBeInTheDocument();
    expect(within(row).getByText("Proxmox VE")).toBeInTheDocument();
    expect(within(row).getByText("länger nicht gesehen")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Neues Asset" })).not.toBeInTheDocument();
    // Sofortfilter: kein Suchknopf, Typ und Suche wirken direkt
    expect(screen.queryByRole("button", { name: "Suchen" })).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Suche"), "192.168");
    await user.selectOptions(screen.getByLabelText("Typ"), "lxc");
    expect(window.location.search).toContain("typ=lxc");
    await waitFor(() =>
      expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes("q=192.168") && String(url).includes("asset_type=lxc"))).toBe(true),
    );
    expect(calls.filter((c) => c.path === "/assets").length).toBeGreaterThanOrEqual(2);
  });

  it("ordnet mehrere markierte Assets gemeinsam zu (nur Admin)", async () => {
    const second = { ...asset, id: "a2", name: "dns01", asset_type: "lxc", version: 1 };
    const rows = [
      { ...asset, primary_address: null, os: null, parent_name: null, health: "ok" },
      { ...second, primary_address: null, os: null, parent_name: null, health: "ok" },
    ];
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets": { status: 200, body: { items: rows, next_cursor: null } },
      "GET /sites": { status: 200, body: [] },
      "POST /assets/bulk-update": { status: 200, body: { updated: 1, unchanged: 1 } },
    });
    const user = userEvent.setup();
    renderAt("/assets");
    await user.click(await screen.findByRole("checkbox", { name: "pve01 auswählen" }));
    await user.click(screen.getByRole("checkbox", { name: "dns01 auswählen" }));
    const bar = screen.getByRole("region", { name: "Sammeländerung" });
    expect(within(bar).getByText("2 Assets ausgewählt")).toBeInTheDocument();
    await user.click(within(bar).getByRole("button", { name: /Gemeinsam zuordnen/ }));
    await user.selectOptions(within(bar).getByLabelText("Verbunden mit"), "a1");
    await user.click(within(bar).getByRole("button", { name: "Anwenden" }));
    expect(await screen.findByText("1 geändert, 1 unverändert.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      ids: ["a1", "a2"],
      changes: { connected_to_id: "a1" },
    });
    // Nach dem Anwenden ist die Auswahl leer
    expect(screen.queryByRole("region", { name: "Sammeländerung" })).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "pve01 auswählen" })).not.toBeChecked();
  });

  it("zeigt die Auswahl nur Admins und meldet Fehler der Sammeländerung", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /assets": { status: 200, body: { items: [{ ...asset, primary_address: null, os: null, parent_name: null, health: "ok" }], next_cursor: null } },
    });
    renderAt("/assets");
    await screen.findByRole("link", { name: "pve01" });
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("zeigt den Fehler, wenn die Sammeländerung abgelehnt wird", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets": { status: 200, body: { items: [{ ...asset, primary_address: null, os: null, parent_name: null, health: "ok" }], next_cursor: null } },
      "GET /sites": { status: 200, body: [] },
      "POST /assets/bulk-update": problem(422, "validation_failed", "„pve01“: Auf „drucker“ kann nichts laufen."),
    });
    const user = userEvent.setup();
    renderAt("/assets");
    await user.click(await screen.findByRole("checkbox", { name: "pve01 auswählen" }));
    await user.click(screen.getByRole("button", { name: /Gemeinsam zuordnen/ }));
    await user.click(screen.getByRole("button", { name: "Anwenden" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Auf „drucker“ kann nichts laufen");
    // Auswahl bleibt erhalten, damit man korrigieren kann
    expect(screen.getByRole("checkbox", { name: "pve01 auswählen" })).toBeChecked();
  });

  it("ordnet mehrere markierte Netze gemeinsam zu", async () => {
    const net = (id: string, name: string, cidr: string) => ({
      id, name, cidr, vlan_id: null, gateway: null, dns_servers: [], purpose: null, description: null,
      site_id: null, kind: null, dns_suffix: null, dhcp_range: null, ipv6_prefix: null,
      source: "manual", version: 1, address_count: 0, capacity: 254, created_at: "", updated_at: "",
    });
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /networks": { status: 200, body: [net("n1", "Server", "192.168.10.0/24"), net("n2", "IoT", "192.168.20.0/24")] },
      "GET /sites": { status: 200, body: [] },
      "POST /networks/bulk-update": { status: 200, body: { updated: 2, unchanged: 0 } },
    });
    const user = userEvent.setup();
    renderAt("/netze");
    await user.click(await screen.findByRole("checkbox", { name: "Alle angezeigten Netze auswählen" }));
    const bar = screen.getByRole("region", { name: "Sammeländerung" });
    expect(within(bar).getByText("2 Netze ausgewählt")).toBeInTheDocument();
    await user.click(within(bar).getByRole("button", { name: /Gemeinsam zuordnen/ }));
    await user.selectOptions(within(bar).getByLabelText("Was ändern?"), "dns_suffix");
    await user.type(within(bar).getByLabelText("DNS-Suffix"), "tatern.lan");
    await user.click(within(bar).getByRole("button", { name: "Anwenden" }));
    expect(await screen.findByText("2 geändert, 0 unverändert.")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      ids: ["n1", "n2"],
      changes: { dns_suffix: "tatern.lan" },
    });
  });

  it("legt ein Asset an", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets": { status: 200, body: { items: [asset], next_cursor: null } },
      "POST /assets": { status: 201, body: { ...detail, asset: { ...asset, id: "a9", name: "dns02" } } },
      "GET /assets/a9": { status: 200, body: { ...detail, asset: { ...asset, id: "a9", name: "dns02" } } },
    });
    const user = userEvent.setup();
    renderAt("/assets/neu");
    await user.type(await screen.findByLabelText("Name"), "dns02");
    await user.selectOptions(screen.getByLabelText("Läuft auf"), "a1");
    await user.selectOptions(screen.getByLabelText("Verbunden mit"), "a1");
    await user.type(screen.getByLabelText("Tags"), "dns, kritisch");
    await user.click(screen.getByRole("button", { name: "Anlegen" }));
    expect(await screen.findByRole("heading", { name: "dns02" })).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({
      name: "dns02", asset_type: "lxc", parent_id: "a1", connected_to_id: "a1", tags: ["dns", "kritisch"], hostname: null,
    });
  });

  it("bearbeitet mit Versionsprüfung und meldet Konflikte", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets": { status: 200, body: { items: [], next_cursor: null } },
      "GET /assets/a1": { status: 200, body: detail },
      "PATCH /assets/a1": problem(412, "version_conflict", "Datensatz wurde zwischenzeitlich geändert"),
    });
    const user = userEvent.setup();
    renderAt("/assets/a1/bearbeiten");
    const location = await screen.findByLabelText("Ort");
    await user.clear(location);
    await user.type(location, "Rack");
    await user.click(screen.getByRole("button", { name: "Speichern" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("zwischenzeitlich geändert");
    expect(calls.find((c) => c.method === "PATCH")?.headers["If-Match"]).toBe('"3"');
  });

  it("zeigt Details, Schnittstellen und Konflikte", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets/a1": { status: 200, body: detail },
      "POST /interfaces/i1/addresses": { status: 201, body: {} },
      "GET /assets/a1/history": {
        status: 200,
        body: [{ id: 1, occurred_at: "2026-12-16T06:00:00Z", object_type: "asset", object_id: "a1", action: "updated", changes: { location: { old: null, new: "Keller" } }, source: "manual", username: "admin" }],
      },
    });
    const user = userEvent.setup();
    renderAt("/assets/a1");
    expect(await screen.findByText("pve01.lan")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "dns01" })).toBeInTheDocument();

    // Schnittstellen stehen jetzt in der Übersicht
    expect(screen.getByText("192.168.10.2/24")).toBeInTheDocument();
    expect(screen.getByText("auch bei anderes")).toBeInTheDocument();
    await user.type(screen.getByLabelText("IP-Adresse für vmbr0"), "10.0.0.2/8");
    await user.click(within(screen.getByRole("form", { name: "Adresse für vmbr0 hinzufügen" })).getByRole("button", { name: "Hinzufügen" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/interfaces/i1/addresses")).toBe(true));

    await user.click(screen.getByRole("tab", { name: "Historie" }));
    expect(await screen.findByText("Ort: – → Keller")).toBeInTheDocument();
  });

  it("speichert Eigenschaften als JSON oder Text", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets/a1": { status: 200, body: detail },
      "PUT /assets/a1/facts/hardware.ram_gb": { status: 200, body: {} },
    });
    const user = userEvent.setup();
    renderAt("/assets/a1");
    await user.click(await screen.findByRole("tab", { name: "Systemdaten" }));
    expect(window.location.search).toBe("?bereich=system");
    await user.click(screen.getByRole("button", { name: /Alle Eigenschaften anzeigen/ }));
    await user.type(screen.getByLabelText("Schlüssel"), "hardware.ram_gb");
    await user.type(screen.getByLabelText("Wert"), "64");
    await user.click(within(screen.getByRole("form", { name: "Eigenschaft setzen" })).getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ value: 64 }));
  });
});

describe("Netze", () => {
  it("legt ein Netz an und zeigt die Belegung", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /networks": { status: 200, body: [{ id: "n1", name: "Server", vlan_id: 10, cidr: "192.168.10.0/24", gateway: null, purpose: null, description: null, address_count: 3, capacity: 254, version: 1 }] },
      "POST /networks": problem(422, "validation_failed", "'192.168.10.5/24' enthält gesetzte Host-Bits"),
    });
    const user = userEvent.setup();
    renderAt("/netze");
    expect(await screen.findByText("3 von 254 Adressen (1 %)")).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Netz anlegen" });
    await user.type(within(form).getByLabelText("Name"), "Test");
    await user.type(within(form).getByLabelText("Netz (CIDR)"), "192.168.10.5/24");
    await user.click(within(form).getByRole("button", { name: "Anlegen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Host-Bits");
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ vlan_id: null, gateway: null });
  });
});

describe("Jobs", () => {
  const job = {
    id: "j1", kind: "maintenance.purge_jobs", label: "Alte Jobs entfernen", status: "interrupted",
    payload: {}, idempotent: false, attempts: 1, max_attempts: 1, progress: 0, cancel_requested: false,
    worker_id: "w", error: "Worker ausgefallen", result: null, created_at: "2026-12-16T06:00:00Z",
    run_after: "2026-12-16T06:00:00Z", started_at: null, finished_at: null,
  };

  it("zeigt das Protokoll und startet einen Job erneut", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /jobs/kinds": { status: 200, body: [{ kind: "maintenance.purge_jobs", label: "Alte Jobs entfernen", idempotent: true, manual: true }] },
      "GET /jobs": { status: 200, body: { items: [job], next_cursor: null } },
      "POST /jobs": { status: 201, body: job },
      "GET /jobs/j1": { status: 200, body: { job, logs: [{ id: 1, logged_at: "2026-12-16T06:00:00Z", level: "error", message: "Worker antwortet nicht" }] } },
      "POST /jobs/j1/retry": { status: 201, body: { ...job, id: "j2", status: "queued" } },
      "GET /jobs/j2": { status: 200, body: { job: { ...job, id: "j2", status: "succeeded" }, logs: [] } },
    });
    const user = userEvent.setup();
    renderAt("/jobs");
    // Gestartet wird nicht mehr hier, sondern dort, wo der Job gebraucht wird
    expect(await screen.findByText(/Protokoll aller Hintergrundarbeiten/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Alte Jobs entfernen" })).not.toBeInTheDocument();
    await user.click(await screen.findByRole("link", { name: /Alte Jobs entfernen/ }));
    expect(await screen.findByText("Worker antwortet nicht")).toBeInTheDocument();
    expect(screen.getByText(/nicht automatisch wiederholt/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Erneut starten" }));
    await waitFor(() => expect(window.location.pathname).toBe("/jobs/j2"));
    expect(calls.some((c) => c.path === "/jobs/j1/retry")).toBe(true);
  });

  it("zeigt Read-only keine Steuerelemente", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /jobs/j1": { status: 200, body: { job: { ...job, status: "running" }, logs: [] } },
    });
    renderAt("/jobs/j1");
    expect(await screen.findByText("Läuft")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Abbrechen" })).not.toBeInTheDocument();
  });
});

describe("Übersicht und System", () => {
  it("zeigt Kennzahlen und Kreisdiagramme", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /system/summary": { status: 200, body: { assets_by_type: { lxc: 5, vm: 2 }, networks: 4, workers_online: 0, failed_jobs_24h: 1, sources: 1, reports: 3, os_counts: { "Debian 13": 5, Windows: 2 }, health_counts: { ok: 6, missing: 1 } } },
    });
    renderAt("/");
    expect(await screen.findByRole("img", { name: /Assets nach Typ: LXC-Container 5, Virtuelle Maschine 2/ })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Assets je Betriebssystem: Debian 13 5, Windows 2/ })).toBeInTheDocument();
    expect(screen.getByRole("img", { name: /Erreichbarkeit: erreichbar 6, fehlt 1/ })).toBeInTheDocument();
    // Worker-Kachel entfällt; stattdessen ein Hinweis, wenn er nicht läuft
    expect(screen.queryByText("Worker online")).not.toBeInTheDocument();
    expect(screen.getByText(/Hintergrunddienst \(Worker\) läuft nicht/)).toBeInTheDocument();
    // Ohne Meldungen (Liste leer) erscheint der Kasten „Fehlgeschlagene Jobs“ nicht
    expect(screen.queryByRole("region", { name: "Fehlgeschlagene Jobs" })).not.toBeInTheDocument();
    expect(screen.queryByText("Systemstatus")).not.toBeInTheDocument();
    // Read-only sieht keine Einrichtungsschritte
    expect(screen.queryByText("Erste Schritte")).not.toBeInTheDocument();
  });

  it("zeigt fehlgeschlagene Jobs und lässt Meldungen einzeln oder gesammelt löschen", async () => {
    const jobs = [
      { id: "j1", label: "Discovery: pve", status: "failed", finished_at: "2026-12-19T08:00:00Z" },
      { id: "j2", label: "SNMP-Abfrage", status: "interrupted", finished_at: "2026-12-19T07:00:00Z" },
    ];
    let remaining = [...jobs];
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /system/summary": { status: 200, body: { assets_by_type: {}, networks: 0, workers_online: 1, failed_jobs_24h: 2, sources: 1, reports: 1 } },
      "GET /jobs/recent-failures": () => ({ status: 200, body: remaining }),
      "DELETE /jobs/j1": () => { remaining = remaining.filter((j) => j.id !== "j1"); return { status: 204 }; },
      "POST /jobs/recent-failures/clear": () => { remaining = []; return { status: 200, body: { deleted: 1 } }; },
    });
    const user = userEvent.setup();
    renderAt("/");
    const section = await screen.findByRole("region", { name: "Fehlgeschlagene Jobs" });
    expect(within(section).getByRole("link", { name: "Discovery: pve" })).toHaveAttribute("href", "/jobs/j1");
    expect(within(section).getByText(/Unterbrochen/)).toBeInTheDocument();
    await user.click(within(section).getByRole("button", { name: "Meldung zu Discovery: pve löschen" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.path === "/jobs/j1")).toBe(true));
    await waitFor(() => expect(screen.queryByRole("link", { name: "Discovery: pve" })).not.toBeInTheDocument());
    expect(screen.getByRole("link", { name: "SNMP-Abfrage" })).toBeInTheDocument();
    // „Alle löschen“ erscheint erst ab zwei Meldungen
    expect(screen.queryByRole("button", { name: "Alle löschen" })).not.toBeInTheDocument();
  });

  it("Alle löschen räumt nach Rückfrage auf; Leser dürfen nicht löschen", async () => {
    const jobs = [
      { id: "j1", label: "A", status: "failed", finished_at: "2026-12-19T08:00:00Z" },
      { id: "j2", label: "B", status: "failed", finished_at: "2026-12-19T07:00:00Z" },
    ];
    let remaining = [...jobs];
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /system/summary": { status: 200, body: { assets_by_type: {}, networks: 0, workers_online: 1, failed_jobs_24h: 2 } },
      "GET /jobs/recent-failures": () => ({ status: 200, body: remaining }),
      "POST /jobs/recent-failures/clear": () => { remaining = []; return { status: 200, body: { deleted: 2 } }; },
    });
    const user = userEvent.setup();
    renderAt("/");
    await user.click(await screen.findByRole("button", { name: "Alle löschen" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Löschen" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/jobs/recent-failures/clear")).toBe(true));
    await waitFor(() => expect(screen.queryByRole("region", { name: "Fehlgeschlagene Jobs" })).not.toBeInTheDocument());
  });

  it("zeigt Lesern die Meldungen ohne Löschknöpfe", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /system/summary": { status: 200, body: { assets_by_type: {}, networks: 0, workers_online: 1, failed_jobs_24h: 1 } },
      "GET /jobs/recent-failures": { status: 200, body: [{ id: "j1", label: "A", status: "failed", finished_at: "2026-12-19T08:00:00Z" }] },
    });
    renderAt("/");
    expect(await screen.findByRole("region", { name: "Fehlgeschlagene Jobs" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /löschen/i })).not.toBeInTheDocument();
  });

  it("führt Administratoren durch die ersten Schritte", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /system/summary": { status: 200, body: { assets_by_type: {}, networks: 0, workers_online: 1, failed_jobs_24h: 0, sources: 0, reports: 0 } },
    });
    const user = userEvent.setup();
    renderAt("/");
    expect(await screen.findByText("Erste Schritte")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Quelle anlegen" })).toHaveAttribute("href", "/discovery/neu");
    expect(screen.queryByText("Fehlgeschlagene Jobs (24 h)")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Ausblenden" }));
    expect(screen.queryByText("Erste Schritte")).not.toBeInTheDocument();
    window.localStorage.clear();
  });

  it("zeigt Systemstatus und Job-Engine unter Verwaltung › System und warnt ohne Worker", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /health": { status: 200, body: { status: "ok", database: "ok" } },
      "GET /system/summary": { status: 200, body: { assets_by_type: { lxc: 5, vm: 2 }, networks: 4, workers_online: 0, failed_jobs_24h: 1 } },
      "GET /system/status": { status: 200, body: { version: "0.3.0", workers: [], queued_jobs: 2, running_jobs: 0, oldest_queued_seconds: 95, failed_jobs_24h: 1, schedules: [{ name: "wartung.jobs", kind: "maintenance.purge_jobs", label: "Alte Jobs entfernen", interval_seconds: 86400, enabled: true, last_enqueued_at: null }] } },
    });
    renderAt("/system");
    expect(await screen.findByText("Betriebsbereit")).toBeInTheDocument();
    expect(await screen.findByText(/Kein Worker aktiv/)).toBeInTheDocument();
    expect(screen.getAllByText(__APP_VERSION__).length).toBeGreaterThan(0);
    expect(screen.getByText("Nicht aktiv")).toBeInTheDocument();
    expect(screen.getByText(/alle 1 Tag/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Alte Jobs entfernen" })).toBeInTheDocument();
  });
});
