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

const report = {
  id: "r1", scope: "all", asset_id: null, title: "Homelab-Dokumentation",
  filename: "nexora-gesamt-20261216-120000-abcdef.pdf", size_bytes: 24576, created_at: "2026-12-16T11:00:00Z",
};

describe("Berichte", () => {
  it("listet Berichte mit Download-Link und startet einen Gesamtbericht", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /reports": { status: 200, body: [report] },
      "POST /reports": { status: 202, body: { job_id: "j9" } },
      "GET /jobs/j9": { status: 200, body: { job: { id: "j9", status: "succeeded", progress: 100, error: null, result: { report_id: "r2" } }, logs: [] } },
      "POST /reports/bulk-delete": { status: 200, body: { deleted: 1, errors: [] } },
    });
    const user = userEvent.setup();
    renderAt("/berichte");
    const link = await screen.findByRole("link", { name: "Herunterladen" });
    expect(link).toHaveAttribute("href", "/api/v1/reports/r1/download");
    expect(screen.getByRole("link", { name: "Ansehen" })).toHaveAttribute("href", "/api/v1/reports/r1/download?inline=true");
    expect(screen.getByText("Gesamt")).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /Kurzfassung/ }));
    await user.click(screen.getByRole("button", { name: "Bericht erstellen" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ scope: "all", detail: "compact" }));
    // Die Seite bleibt auf „Berichte“, meldet den Abschluss und bietet die Vorschau an
    expect(await screen.findByText(/Bericht fertig/)).toBeInTheDocument();
    expect(window.location.pathname).toBe("/berichte");
    expect(screen.getAllByRole("link", { name: "Ansehen" }).some((l) => l.getAttribute("href") === "/api/v1/reports/r2/download?inline=true")).toBe(true);

    // Mehrfachauswahl löschen – mit eigenem Bestätigungsdialog
    await user.click(screen.getByRole("button", { name: "Alle auswählen" }));
    await user.click(screen.getByRole("button", { name: "Ausgewählte löschen (1)" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Löschen" }));
    expect(await screen.findByText("1 Bericht(e) gelöscht.")).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/reports/bulk-delete")?.body).toEqual({ ids: ["r1"] });
  });

  it("zeigt Read-only nur Downloads", async () => {
    mockApi({ "GET /auth/me": { status: 200, body: READER }, "GET /reports": { status: 200, body: [report] } });
    renderAt("/berichte");
    expect(await screen.findByRole("link", { name: "Herunterladen" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Bericht erstellen" })).not.toBeInTheDocument();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Löschen" })).not.toBeInTheDocument();
  });

  it("startet den Bericht eines Assets", async () => {
    const asset = {
      id: "a1", name: "nas", asset_type: "nas", status: "active", parent_id: null, hostname: null, description: null,
      location: null, manufacturer: null, model: null, serial_number: null, tags: [], source: "manual", locked_fields: [],
      last_seen_at: null, created_at: "2026-12-16T06:00:00Z", updated_at: "2026-12-16T06:00:00Z", version: 1,
    };
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /assets/a1": {
        status: 200,
        body: { asset, parent: null, children: [], interfaces: [], addresses: [], facts: [],
          network: { primary_address: null, interface: null, network: null, subnet: null, gateway: null, gateway_source: null, dns_servers: [], dns_source: null } },
      },
      "POST /reports": { status: 202, body: { job_id: "j8" } },
      "GET /jobs/j8": { status: 404, body: { status: 404, code: "not_found", title: "x" } },
    });
    const user = userEvent.setup();
    renderAt("/assets/a1");
    await user.click(await screen.findByRole("button", { name: "PDF-Bericht" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ scope: "asset", asset_id: "a1" }));
  });
});
