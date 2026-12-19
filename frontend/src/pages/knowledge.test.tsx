import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { createQueryClient } from "../App";
import { formatValue, type FieldDef } from "../api/knowledge";
import { ADMIN, READER, mockApi, problem } from "../test/mockApi";

function renderAt(path: string) {
  window.history.pushState({}, "", path);
  return render(<App client={createQueryClient()} />);
}

beforeEach(() => {
  document.cookie = "__Host-nexora_csrf=t; Secure; Path=/";
});
afterEach(() => vi.unstubAllGlobals());

const wlan = {
  id: "t-wlan",
  key: "wlan",
  name: "WLAN",
  description: "Funknetze",
  icon: "wifi",
  builtin: true,
  position: 30,
  record_count: 1,
  version: 1,
  fields: [
    { key: "ssid", label: "SSID", type: "text", required: true },
    { key: "sicherheit", label: "Sicherheit", type: "select", required: false, options: ["WPA3", "WPA2"] },
    { key: "kennwort", label: "Kennwort", type: "secret", required: false },
    { key: "aps", label: "Access-Points", type: "asset", required: false, multiple: true },
    { key: "geprueft", label: "Geprüft am", type: "date", required: false, expiry: true },
  ],
};
const record = {
  id: "r1",
  template: { id: "t-wlan", key: "wlan", name: "WLAN", icon: "wifi" },
  title: "Client-WLAN",
  site: { id: "s1", name: "Tatern" },
  values: { ssid: "Haus", sicherheit: "WPA2", aps: ["a1"], geprueft: "2027-01-31" },
  secrets_set: ["kennwort"],
  links: { a1: { kind: "asset", name: "AP01" } },
  pinned: true,
  updated_at: "2026-12-18T08:00:00Z",
  version: 2,
};
const assets = {
  items: [{ id: "a1", name: "AP01", asset_type: "access_point", status: "active", tags: [] }],
  next_cursor: null,
};

describe("Feldwerte", () => {
  it("formatiert Datum, Zahl, Ja/Nein und Verweise", () => {
    const f = (type: FieldDef["type"]): FieldDef => ({ key: "x", label: "X", type, required: false });
    expect(formatValue(f("date"), "2027-01-31", {})).toBe("31.01.2027");
    expect(formatValue(f("bool"), false, {})).toBe("nein");
    expect(formatValue(f("number"), 1000, {})).toBe("1.000");
    expect(formatValue(f("asset"), ["a1", "weg"], { a1: { kind: "asset", name: "AP01" } })).toBe("AP01, (gelöscht)");
    expect(formatValue(f("text"), null, {})).toBe("–");
  });
});

describe("Dokumentation", () => {
  it("listet Vorlagen und Einträge und filtert nach Vorlage", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /doc-templates": { status: 200, body: [wlan] },
      "GET /sites": { status: 200, body: [] },
      "GET /doc-records": { status: 200, body: [record] },
    });
    const user = userEvent.setup();
    renderAt("/doku");
    expect(await screen.findByText("Client-WLAN")).toBeInTheDocument();
    expect(screen.getByText("Wichtig")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Neuer Eintrag" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /WLAN/ }));
    await waitFor(() =>
      expect(calls.some((c) => c.method === "GET" && c.path === "/doc-records")).toBe(true),
    );
  });

  it("zeigt Geheimnisse nur maskiert; ohne Recht kein Kopieren und kein QR-Code", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /doc-templates": { status: 200, body: [wlan] },
      "GET /doc-records/r1": { status: 200, body: record },
    });
    renderAt("/doku/r1");
    expect(await screen.findByText("verschlüsselt hinterlegt")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "AP01" })).toHaveAttribute("href", "/assets/a1");
    expect(screen.getByText("31.01.2027")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /kopieren/i })).not.toBeInTheDocument();
    expect(screen.queryByText("Gäste verbinden")).not.toBeInTheDocument();
  });

  it("kopiert ein Geheimnis mit Recht in die Zwischenablage", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: { ...READER, can_reveal_secrets: true } },
      "GET /doc-templates": { status: 200, body: [wlan] },
      "GET /doc-records/r1": { status: 200, body: record },
      "POST /doc-records/r1/secrets/kennwort/reveal": { status: 200, body: { value: "geheim" } },
    });
    const user = userEvent.setup();
    // nach userEvent.setup(), das eine eigene Zwischenablage einrichtet
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderAt("/doku/r1");
    await user.click(await screen.findByRole("button", { name: "Kennwort kopieren" }));
    await waitFor(() => expect(writeText).toHaveBeenCalledWith("geheim"));
    expect(calls.find((c) => c.path.endsWith("/reveal"))?.headers["X-CSRF-Token"]).toBe("t");
    expect(screen.getByText("Gäste verbinden")).toBeInTheDocument();
    expect(screen.queryByText("geheim")).not.toBeInTheDocument();
  });

  it("zeigt ein Geheimnis auf Wunsch im Klartext und blendet es wieder aus", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: { ...READER, can_reveal_secrets: true } },
      "GET /doc-templates": { status: 200, body: [wlan] },
      "GET /doc-records/r1": { status: 200, body: record },
      "POST /doc-records/r1/secrets/kennwort/reveal": { status: 200, body: { value: "geheim-123" } },
    });
    const user = userEvent.setup();
    renderAt("/doku/r1");
    expect(screen.queryByText("geheim-123")).not.toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Kennwort anzeigen" }));
    expect(await screen.findByLabelText("Kennwort im Klartext")).toHaveTextContent("geheim-123");
    expect(calls.filter((c) => c.path.endsWith("/reveal"))).toHaveLength(1);
    await user.click(screen.getByRole("button", { name: "Kennwort verbergen" }));
    expect(screen.queryByText("geheim-123")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Kennwort anzeigen" })).toBeInTheDocument();
  });

  it("zeigt ohne Recht keinen Anzeigen-Knopf", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /doc-templates": { status: 200, body: [wlan] },
      "GET /doc-records/r1": { status: 200, body: record },
    });
    renderAt("/doku/r1");
    await screen.findByText("verschlüsselt hinterlegt");
    expect(screen.queryByRole("button", { name: /anzeigen/i })).not.toBeInTheDocument();
  });

  it("zeigt den WLAN-QR-Code als data:-URL (CSP erlaubt kein blob:) und lädt ihn herunter", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: { ...READER, can_reveal_secrets: true } },
      "GET /doc-templates": { status: 200, body: [wlan] },
      "GET /doc-records/r1": { status: 200, body: record },
    });
    const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"><path d="M0 0h1v1H0z"/></svg>';
    const original = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
      if (input === "/api/v1/doc-records/r1/wifi-qr") {
        calls.push({ method: "POST", path: "/doc-records/r1/wifi-qr", body: undefined, headers: (init?.headers ?? {}) as Record<string, string> });
        return new Response(svg, { status: 200, headers: { "Content-Type": "image/svg+xml" } });
      }
      return original(input, init);
    }));
    const createObjectURL = vi.fn(() => "blob:x");
    Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    const user = userEvent.setup();
    renderAt("/doku/r1");
    await user.click(await screen.findByRole("button", { name: "QR-Code zum Verbinden anzeigen" }));
    const image = await screen.findByRole("img", { name: "QR-Code zum Verbinden mit dem WLAN" });
    expect(image.getAttribute("src")).toMatch(/^data:image\/svg\+xml;charset=utf-8,/);
    expect(decodeURIComponent(image.getAttribute("src") ?? "")).toContain("<svg");
    expect(calls.find((c) => c.path.endsWith("/wifi-qr"))?.headers["X-CSRF-Token"]).toBe("t");

    await user.click(screen.getByRole("button", { name: "Als SVG herunterladen" }));
    expect(createObjectURL).toHaveBeenCalledTimes(1);
    const blob = (createObjectURL.mock.calls[0] as unknown as [Blob])[0];
    expect(await blob.text()).toBe(svg);
    expect(click).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Als PNG herunterladen" })).toBeInTheDocument();
    click.mockRestore();
  });

  it("legt einen Eintrag an: Geheimnisse getrennt von den Werten", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /doc-templates": { status: 200, body: [wlan] },
      "GET /sites": { status: 200, body: [{ id: "s1", name: "Tatern", address: null, description: null, asset_count: 0, network_count: 0, version: 1 }] },
      "GET /assets": { status: 200, body: assets },
      "POST /doc-records": { status: 201, body: { ...record, id: "r2" } },
      "GET /doc-records/r2": { status: 200, body: { ...record, id: "r2" } },
    });
    const user = userEvent.setup();
    renderAt("/doku/neu?vorlage=wlan");
    await user.type(await screen.findByLabelText("Titel *"), "Gast");
    await user.type(screen.getByLabelText("SSID *"), "Gastnetz");
    await user.selectOptions(screen.getByLabelText("Sicherheit"), "WPA3");
    await user.type(screen.getByLabelText("Kennwort"), "Gast-Kennwort-1");
    await user.selectOptions(screen.getByLabelText("Access-Points"), "a1");
    await user.selectOptions(screen.getByLabelText("Standort"), "s1");
    await user.click(screen.getByRole("button", { name: "Anlegen" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/doc-records")).toBe(true));
    const body = calls.find((c) => c.method === "POST" && c.path === "/doc-records")?.body as Record<string, unknown>;
    expect(body).toMatchObject({
      template_id: "t-wlan",
      title: "Gast",
      site_id: "s1",
      values: { ssid: "Gastnetz", sicherheit: "WPA3", aps: ["a1"] },
      secrets: { kennwort: "Gast-Kennwort-1" },
    });
    expect(JSON.stringify((body as { values: unknown }).values)).not.toContain("Gast-Kennwort");
  });

  it("zeigt Fehler des Servers beim Speichern", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /doc-templates": { status: 200, body: [wlan] },
      "GET /sites": { status: 200, body: [] },
      "GET /assets": { status: 200, body: assets },
      "POST /doc-records": problem(422, "validation_failed", "„SSID“ scheint ein Passwort im Klartext zu enthalten."),
    });
    const user = userEvent.setup();
    renderAt("/doku/neu?vorlage=wlan");
    await user.type(await screen.findByLabelText("Titel *"), "X");
    await user.type(screen.getByLabelText("SSID *"), "Passwort: x");
    await user.click(screen.getByRole("button", { name: "Anlegen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Klartext");
  });
});

describe("Vorlagen", () => {
  it("legt eine Vorlage mit erzeugten Feldschlüsseln an", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /doc-templates": { status: 200, body: [wlan] },
      "POST /doc-templates": { status: 201, body: { ...wlan, id: "t2", key: "drucker", name: "Drucker", builtin: false } },
    });
    const user = userEvent.setup();
    renderAt("/vorlagen");
    await user.click(await screen.findByRole("button", { name: "Neue Vorlage" }));
    await user.type(screen.getByLabelText("Name"), "Drucker");
    await user.click(screen.getByRole("button", { name: "Feld hinzufügen" }));
    await user.type(screen.getByLabelText("Bezeichnung"), "Admin-PIN Gerät");
    await user.selectOptions(screen.getByLabelText("Typ"), "secret");
    await user.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.path === "/doc-templates")).toBe(true));
    const body = calls.find((c) => c.method === "POST")?.body as { fields: Record<string, unknown>[] };
    expect(body.fields).toEqual([{ key: "admin_pin_geraet", label: "Admin-PIN Gerät", type: "secret", required: false }]);
  });
});

describe("Notfallexport", () => {
  it("verlangt das Recht und lädt das Archiv herunter", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: { ...ADMIN, can_reveal_secrets: true } },
      "GET /reports": { status: 200, body: [] },
      "GET /jobs": { status: 200, body: { items: [], next_cursor: null } },
    });
    // Download-Antwort für den Export separat nachbilden
    const original = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: string, init?: RequestInit) => {
      if (input === "/api/v1/emergency-export") {
        calls.push({ method: "POST", path: "/emergency-export", body: JSON.parse(String(init?.body)), headers: (init?.headers ?? {}) as Record<string, string> });
        return new Response("7z", { status: 200, headers: { "Content-Disposition": 'attachment; filename="nexora-notfall-1.7z"' } });
      }
      return original(input, init);
    }));
    const createObjectURL = vi.fn(() => "blob:x");
    Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() });
    const user = userEvent.setup();
    renderAt("/berichte");
    await user.click(await screen.findByRole("button", { name: "Notfallexport erstellen …" }));
    await user.type(screen.getByLabelText("Dein Anmeldepasswort"), "Login-Passwort-1");
    await user.type(screen.getByLabelText("Passphrase für das Archiv"), "Notfall-Kiste-2026");
    await user.type(screen.getByLabelText("Passphrase wiederholen"), "Notfall-Kiste-2026");
    await user.click(screen.getByRole("button", { name: "Archiv herunterladen" }));
    expect(await screen.findByText("nexora-notfall-1.7z wurde heruntergeladen.")).toBeInTheDocument();
    const call = calls.find((c) => c.path === "/emergency-export");
    expect(call?.body).toEqual({ login_password: "Login-Passwort-1", passphrase: "Notfall-Kiste-2026", passphrase_repeat: "Notfall-Kiste-2026" });
    expect(call?.headers["X-CSRF-Token"]).toBe("t");
    expect(createObjectURL).toHaveBeenCalled();
  });

  it("weist ohne Recht darauf hin", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /reports": { status: 200, body: [] },
      "GET /jobs": { status: 200, body: { items: [], next_cursor: null } },
    });
    renderAt("/berichte");
    expect(await screen.findByText(/Dafür brauchst Du das Recht/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Notfallexport erstellen …" })).not.toBeInTheDocument();
  });
});

describe("Standorte", () => {
  it("legt einen Standort an", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /sites": { status: 200, body: [] },
      "POST /sites": { status: 201, body: {} },
    });
    const user = userEvent.setup();
    renderAt("/standorte");
    await user.click(await screen.findByRole("button", { name: "Standort hinzufügen" }));
    await user.type(screen.getByLabelText("Name"), "Harlingen");
    await user.click(screen.getByRole("button", { name: "Speichern" }));
    await waitFor(() => expect(calls.find((c) => c.method === "POST")?.body).toEqual({ name: "Harlingen", address: null, description: null }));
  });
});
