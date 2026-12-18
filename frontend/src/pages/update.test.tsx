import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { createQueryClient } from "../App";
import { ADMIN, READER, mockApi } from "../test/mockApi";
import type { UpdateInfo } from "./UpdateCard";

function renderAt(path: string) {
  window.history.pushState({}, "", path);
  return render(<App client={createQueryClient()} />);
}

beforeEach(() => {
  document.cookie = "__Host-nexora_csrf=t; Secure; Path=/";
});
afterEach(() => vi.unstubAllGlobals());

const BASE: UpdateInfo = {
  current_version: __APP_VERSION__,
  repository: "valoryn93/nexora",
  token_set: false,
  token_set_at: null,
  latest: {
    version: "9.0.0",
    notes: "## Neu\n- Update-Funktion",
    url: "https://github.com/valoryn93/nexora/releases/tag/v9.0.0",
    published_at: "2026-12-18T08:00:00Z",
    installable: true,
  },
  checked_at: "2026-12-18T08:05:00Z",
  check_error: null,
  update_available: true,
  pending: false,
  run: null,
  log: [],
};

const SYSTEM = {
  "GET /health": { status: 200, body: { status: "ok", database: "ok" } },
  "GET /system/summary": { status: 200, body: { assets_by_type: {}, networks: 0, workers_online: 1, failed_jobs_24h: 0 } },
  "GET /system/status": { status: 200, body: { version: "1.1.0", workers: [], queued_jobs: 0, running_jobs: 0, oldest_queued_seconds: null, failed_jobs_24h: 0, schedules: [] } },
};

describe("Updates", () => {
  it("zeigt die neue Version und startet das Update nach Bestätigung", async () => {
    const calls = mockApi({
      ...SYSTEM,
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /system/update": { status: 200, body: BASE },
      "POST /system/update/install": { status: 202, body: { ...BASE, pending: true } },
    });
    const user = userEvent.setup();
    renderAt("/system");
    expect(await screen.findByRole("heading", { name: "Updates" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "9.0.0" })).toHaveAttribute("href", BASE.latest?.url);
    await user.click(screen.getByText("Was ist neu in 9.0.0?"));
    expect(screen.getByText("Update-Funktion")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Update auf 9.0.0 installieren" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("gesichert");
    await user.click(within(dialog).getByRole("button", { name: "Jetzt installieren" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST" && c.path === "/system/update/install")?.body).toEqual({ version: "9.0.0" }));
    expect(await screen.findByText(/Update-Auftrag abgelegt/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Update läuft …" })).toBeDisabled();
  });

  it("bricht ohne Bestätigung ab und zeigt Fortschritt und Protokoll", async () => {
    const calls = mockApi({
      ...SYSTEM,
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /system/update": {
        status: 200,
        body: {
          ...BASE,
          update_available: false,
          run: { state: "failed", version: "9.0.0", from_version: "1.1.0", step: null, message: "Die Prüfsumme des Pakets stimmt nicht – Update abgebrochen.", requested_by: "admin", started_at: "2026-12-18T08:10:00Z", finished_at: "2026-12-18T08:11:00Z" },
          log: ["08:10:00 Lade nexora-9.0.0.tar.gz", "08:10:05 Fehler: Prüfsumme"],
        },
      },
    });
    const user = userEvent.setup();
    renderAt("/system");
    expect(await screen.findByText("Fehlgeschlagen")).toBeInTheDocument();
    expect(screen.getByText(/Prüfsumme des Pakets stimmt nicht/)).toBeInTheDocument();
    await user.click(screen.getByText("Protokoll anzeigen"));
    expect(screen.getByText(/Lade nexora-9.0.0.tar.gz/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /installieren/ })).not.toBeInTheDocument();
    expect(calls.some((c) => c.path === "/system/update/install")).toBe(false);
  });

  it("speichert den Token, ohne ihn wieder anzuzeigen", async () => {
    let info: UpdateInfo = { ...BASE, update_available: false };
    const calls = mockApi({
      ...SYSTEM,
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /system/update": () => ({ status: 200, body: info }),
      "PUT /system/update/token": () => {
        info = { ...info, token_set: true, token_set_at: "2026-12-18T09:00:00Z" };
        return { status: 204 };
      },
    });
    const user = userEvent.setup();
    renderAt("/system");
    const field = await screen.findByLabelText("Token");
    expect(field).toHaveAttribute("type", "password");
    await user.type(field, "github_pat_ABCDEFGHIJKLMNOPQRSTUVWXYZ");
    await user.click(screen.getByRole("button", { name: "Speichern" }));
    expect(await screen.findByText("Token gespeichert (verschlüsselt).")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ token: "github_pat_ABCDEFGHIJKLMNOPQRSTUVWXYZ" });
    expect(await screen.findByLabelText("Neuer Token")).toHaveValue("");
    expect(screen.getByText(/Er wird nie wieder angezeigt/)).toBeInTheDocument();
  });

  it("weist in der Übersicht auf eine neue Version hin", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /system/summary": { status: 200, body: { assets_by_type: {}, networks: 0, workers_online: 1, failed_jobs_24h: 0, update_available: "9.0.0" } },
    });
    renderAt("/");
    expect(await screen.findByText(/Nexora 9.0.0 ist verfügbar/)).toBeInTheDocument();
    expect(screen.getByText(/Ein Administrator kann es/)).toBeInTheDocument();
  });

  it("zeigt Lesern keinen Update-Bereich", async () => {
    const calls = mockApi({ ...SYSTEM, "GET /auth/me": { status: 200, body: READER } });
    renderAt("/system");
    expect(await screen.findByRole("heading", { name: "System" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Updates" })).not.toBeInTheDocument();
    expect(calls.some((c) => c.path === "/system/update")).toBe(false);
  });
});
