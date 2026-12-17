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

const FP = Array.from({ length: 32 }, () => "AB").join(":");

const source = {
  id: "s1", name: "pve1", kind: "pve", base_url: "https://192.168.10.2:8006", token_id: "nexora@pve!discovery",
  tls_mode: "pinned", tls_fingerprint: FP, enabled: true, interval_minutes: 15, auto_accept: false,
  last_run_at: "2026-12-16T06:00:00Z", last_status: "partial", last_message: "1 neu angelegt, 2 zur Freigabe.",
  last_summary: null, pending_candidates: 2, version: 4,
};

const probe = {
  base_url: "https://192.168.10.3:8006", fingerprint: FP, subject: "CN=pve2.lan", issuer: "CN=Proxmox Virtual Environment",
  not_before: "2026-01-01T00:00:00Z", not_after: "2028-01-01T00:00:00Z", self_signed: false,
  trusted_by_system: false, system_error: "self-signed certificate in certificate chain",
};

const candidate = {
  id: "c1", source_id: "s1", source_name: "pve1", external_key: "pve:pve1:lxc:105", asset_type: "lxc", name: "pbs",
  status: "pending", hostname: "pbs", addresses: ["192.168.10.20/24"], macs: ["bc:24:11:00:01:05"],
  facts: { "pve.status": "running", "pve.vmid": 105, "pve.node": "pve1" }, suggested_asset: { id: "a5", name: "PBS-Container", asset_type: "lxc" },
  suggestion_reason: "gleiche MAC-Adresse bc:24:11:00:01:05", first_seen_at: "2026-12-16T06:00:00Z",
  last_seen_at: "2026-12-16T06:15:00Z",
};

describe("Discovery-Quellen", () => {
  it("zeigt Quellen und startet eine Abfrage", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /discovery/sources": { status: 200, body: [source] },
      "POST /discovery/sources/s1/run": { status: 202, body: { job_id: "j7" } },
      "GET /jobs/j7": { status: 200, body: { job: { id: "j7", kind: "discovery.run", label: "Discovery ausführen", status: "queued", progress: 0, attempts: 0, max_attempts: 3, idempotent: true, cancel_requested: false, payload: {}, worker_id: null, error: null, result: null, created_at: "2026-12-16T06:00:00Z", run_after: "2026-12-16T06:00:00Z", started_at: null, finished_at: null }, logs: [] } },
    });
    const user = userEvent.setup();
    renderAt("/discovery");
    expect(await screen.findByRole("heading", { name: "pve1" })).toBeInTheDocument();
    expect(screen.getByText("Unvollständig")).toBeInTheDocument();
    expect(screen.getByText("alle 15 min")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /2 Fund\(e\) warten/ })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Jetzt abfragen" }));
    await waitFor(() => expect(window.location.pathname).toBe("/jobs/j7"));
    expect(calls.some((c) => c.method === "POST" && c.path === "/discovery/sources/s1/run")).toBe(true);
  });

  it("zeigt Read-only keine Steuerelemente", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /discovery/sources": { status: 200, body: [source] },
    });
    renderAt("/discovery");
    expect(await screen.findByRole("heading", { name: "pve1" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Jetzt abfragen" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Quelle hinzufügen" })).not.toBeInTheDocument();
  });

  it("führt durch den Assistenten und legt die Quelle erst nach bestätigtem Fingerabdruck an", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "POST /discovery/probe": { status: 200, body: probe },
      "POST /discovery/sources": { status: 201, body: { ...source, id: "s2", name: "pve2" } },
      "POST /discovery/sources/s2/run": { status: 202, body: { job_id: "j9" } },
      "GET /discovery/sources": { status: 200, body: [source] },
    });
    const user = userEvent.setup();
    renderAt("/discovery/neu");
    // Schritt 1: Art und Adresse – „Weiter“ liest das Zertifikat
    await user.type(await screen.findByLabelText("Name"), "pve2");
    await user.type(screen.getByLabelText("Adresse"), "https://192.168.10.3");
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    // Schritt 2: Zertifikat
    expect(await screen.findByText(FP)).toBeInTheDocument();
    expect(screen.getByText("nicht vertrauenswürdig")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    expect(await screen.findByText(/Fingerabdruck vergleichen und bestätigen/)).toBeInTheDocument();
    await user.click(screen.getByLabelText(/stimmt mit dem Wert auf dem Server überein/));
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    // Schritt 3: Token
    expect(screen.getByLabelText("Token-ID")).toHaveValue("nexora@pve!discovery");
    await user.type(screen.getByLabelText("Token-Geheimnis"), "0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0");
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    // Schritt 4: Zusammenfassung, anlegen und gleich abfragen
    expect(screen.getByText("https://192.168.10.3:8006")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Anlegen und abfragen" }));
    await waitFor(() => expect(window.location.pathname).toBe("/discovery"));
    expect(await screen.findByText(/Die erste Abfrage läuft/)).toBeInTheDocument();
    const post = calls.find((c) => c.method === "POST" && c.path === "/discovery/sources");
    expect(post?.body).toMatchObject({
      name: "pve2", kind: "pve", base_url: "https://192.168.10.3:8006", token_id: "nexora@pve!discovery",
      token_secret: "0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0", tls_mode: "pinned", tls_fingerprint: FP, interval_minutes: 15,
    });
    expect(calls.some((c) => c.path === "/discovery/sources/s2/run")).toBe(true);
  });

  it("fragt alle Quellen auf einmal ab", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /discovery/sources": { status: 200, body: [source] },
      "POST /discovery/run-all": { status: 202, body: { job_ids: ["j1"], skipped: 1 } },
    });
    const user = userEvent.setup();
    renderAt("/discovery");
    await user.click(await screen.findByRole("button", { name: "Alle Quellen jetzt abfragen" }));
    expect(await screen.findByText(/1 Abfrage\(n\) gestartet, 1 lief\(en\) bereits/)).toBeInTheDocument();
    expect(calls.some((c) => c.path === "/discovery/run-all")).toBe(true);
  });

  it("bearbeitet ohne neues Geheimnis und mit Versionsprüfung", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /discovery/sources/s1": { status: 200, body: source },
      "PATCH /discovery/sources/s1": { status: 200, body: { ...source, interval_minutes: 0, version: 5 } },
      "GET /discovery/sources": { status: 200, body: [source] },
    });
    const user = userEvent.setup();
    renderAt("/discovery/s1/bearbeiten");
    const interval = await screen.findByLabelText("Intervall in Minuten");
    await user.clear(interval);
    await user.type(interval, "0");
    await user.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(window.location.pathname).toBe("/discovery"));
    const patch = calls.find((c) => c.method === "PATCH");
    expect(patch?.headers["If-Match"]).toBe('"4"');
    expect(patch?.body).toMatchObject({ interval_minutes: 0, tls_fingerprint: FP });
    expect(patch?.body).not.toHaveProperty("token_secret");
  });

  it("zeigt die Befehle für ein PBS-Token", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "POST /discovery/probe": { status: 200, body: { ...probe, base_url: "https://192.168.10.4:8007" } },
    });
    const user = userEvent.setup();
    renderAt("/discovery/neu");
    await user.selectOptions(await screen.findByLabelText("Art"), "pbs");
    await user.type(screen.getByLabelText("Adresse"), "https://192.168.10.4");
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    await user.click(await screen.findByLabelText(/stimmt mit dem Wert auf dem Server überein/));
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.getByLabelText("Token-ID")).toHaveValue("nexora@pbs!discovery");
    expect(screen.getByText(/proxmox-backup-manager user generate-token/)).toBeInTheDocument();
    // Der Name wird aus Art und Adresse vorgeschlagen
    await user.type(screen.getByLabelText("Token-Geheimnis"), "geheim");
    await user.click(screen.getByRole("button", { name: "Weiter" }));
    expect(screen.getByText("Proxmox Backup Server 192.168.10.4")).toBeInTheDocument();
  });
});

describe("Freigabeliste", () => {
  const unique = { ...candidate, id: "c2", name: "dns", external_key: "pve:pve1:lxc:106", suggested_asset: null, suggestion_reason: null, facts: { "pve.vmid": 106, "pve.node": "pve1" } };
  const unique2 = { ...unique, id: "c3", name: "web", external_key: "pve:pve1:vm:107", asset_type: "vm", facts: { "pve.vmid": 107 } };

  it("trennt eindeutige Funde von prüfbedürftigen und ordnet den Vorschlag zu", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /discovery/candidates": { status: 200, body: [candidate, unique] },
      "POST /discovery/candidates/c1/link": { status: 200, body: { id: "a5", name: "PBS-Container", asset_type: "lxc" } },
    });
    const user = userEvent.setup();
    renderAt("/discovery/freigabe");
    const review = (await screen.findByRole("heading", { name: "Bitte prüfen (1)" })).closest("section") as HTMLElement;
    expect(within(review).getByText(/gleiche MAC-Adresse/)).toBeInTheDocument();
    // Container-ID statt des internen Schlüssels
    expect(within(review).getByText(/CT 105 auf pve1/)).toBeInTheDocument();
    expect(within(review).queryByText("pve:pve1:lxc:105")).not.toBeInTheDocument();
    await user.click(within(review).getByRole("button", { name: "PBS-Container zuordnen" }));
    expect(await screen.findByText("„pbs“ PBS-Container zugeordnet.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/discovery/candidates/c1/link")?.body).toEqual({ asset_id: "a5" });

    const safe = screen.getByRole("heading", { name: "Eindeutige Funde (1)" }).closest("section") as HTMLElement;
    expect(within(safe).getByRole("checkbox", { name: "dns auswählen" })).toBeChecked();
  });

  it("übernimmt alle eindeutigen Funde nach Bestätigung", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /discovery/candidates": { status: 200, body: [candidate, unique, unique2] },
      "POST /discovery/candidates/bulk": { status: 200, body: [{ id: "c2", ok: true, name: "dns", error: null }, { id: "c3", ok: true, name: "web", error: null }] },
    });
    const user = userEvent.setup();
    renderAt("/discovery/freigabe");
    await user.click(await screen.findByRole("button", { name: "Alle eindeutigen übernehmen (2)" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Alle übernehmen" }));
    expect(await screen.findByText("2 Fund(e) übernommen.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/discovery/candidates/bulk")?.body).toEqual({ action: "accept", ids: ["c2", "c3"] });
  });

  it("zeigt Read-only keine Aktionen", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /discovery/candidates": { status: 200, body: [candidate, unique] },
    });
    renderAt("/discovery/freigabe");
    expect(await screen.findByText("pbs")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Als neues Asset übernehmen" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Alle eindeutigen/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });
});

describe("Sicherungsstand und Übersicht", () => {
  it("zeigt den PBS-Stand am Asset", async () => {
    const asset = {
      id: "a5", name: "docker-vm", asset_type: "vm", status: "active", parent_id: null, hostname: null, description: null,
      location: null, manufacturer: null, model: null, serial_number: null, tags: [], source: "discovery", locked_fields: [],
      last_seen_at: "2026-12-16T06:00:00Z", created_at: "2026-12-16T06:00:00Z", updated_at: "2026-12-16T06:00:00Z", version: 2,
    };
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /assets/a5": {
        status: 200,
        body: {
          asset, parent: null, children: [], interfaces: [], addresses: [],
          network: { primary_address: null, interface: null, network: null, subnet: null, gateway: null, gateway_source: null, dns_servers: [], dns_source: null },
          facts: [{ key: "backup", source: "discovery", collected_at: "2026-12-16T06:00:00Z", value: { count: 2, last_at: "2026-12-16T05:00:00Z", verify: "failed", protected: false, size_bytes: 1610612736, datastore: "main", namespace: null, locations: ["main"], checked_at: "2026-12-16T06:00:00Z" } }],
        },
      },
    });
    renderAt("/assets/a5");
    expect(await screen.findByRole("heading", { name: "Sicherung (PBS)" })).toBeInTheDocument();
    expect(screen.getByText("Prüfung fehlgeschlagen")).toBeInTheDocument();
    expect(screen.getByText("1,5 GiB")).toBeInTheDocument();
  });

  it("weist auf offene Funde und Fehler hin", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /health": { status: 200, body: { status: "ok", database: "ok" } },
      "GET /system/summary": { status: 200, body: { assets_by_type: { vm: 1 }, networks: 0, workers_online: 1, failed_jobs_24h: 0, missing_assets: 1, pending_candidates: 3, failed_sources: 1 } },
    });
    renderAt("/");
    expect(await screen.findByRole("link", { name: /3 neue\(r\) Fund\(e\)/ })).toHaveAttribute("href", "/discovery/freigabe");
    expect(screen.getByRole("link", { name: /1 Discovery-Quelle/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /nicht mehr gefunden/ })).toHaveAttribute("href", "/assets?status=missing");
  });
});
