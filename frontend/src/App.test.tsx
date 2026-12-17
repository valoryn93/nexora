import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { createQueryClient } from "./App";
import { ADMIN, HEALTH_OK, READER, UNAUTHENTICATED, mockApi, problem } from "./test/mockApi";

function renderAt(path: string) {
  window.history.pushState({}, "", path);
  return render(<App client={createQueryClient()} />);
}

beforeEach(() => {
  document.cookie = "__Host-nexora_csrf=csrf-test-token; Secure; Path=/";
});

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  document.documentElement.classList.remove("dark");
});

describe("Anmeldung", () => {
  it("leitet ohne Sitzung zur Anmeldung und meldet an", async () => {
    let loggedIn = false;
    const calls = mockApi({
      "GET /auth/me": () => (loggedIn ? { status: 200, body: READER } : UNAUTHENTICATED),
      "POST /auth/login": () => {
        loggedIn = true;
        return { status: 200, body: { status: "ok", user: READER } };
      },
      "GET /health": HEALTH_OK,
    });
    const user = userEvent.setup();
    renderAt("/");

    await user.type(await screen.findByLabelText("Benutzername"), "leser");
    await user.type(screen.getByLabelText("Passwort"), "Geheimes-Passwort-1");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));

    expect(await screen.findByRole("heading", { name: "Übersicht" })).toBeInTheDocument();
    // Read-only sieht keine Verwaltungsbereiche.
    await user.click(screen.getByRole("link", { name: "Verwaltung" }));
    expect(await screen.findByRole("link", { name: "Jobs" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Benutzer" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Mein Konto" })).toBeInTheDocument();
    const loginCall = calls.find((c) => c.path === "/auth/login");
    expect(loginCall?.body).toEqual({ username: "leser", password: "Geheimes-Passwort-1" });
    expect(loginCall?.headers["X-CSRF-Token"]).toBe("csrf-test-token");
  });

  it("zeigt Fehler bei falschen Zugangsdaten", async () => {
    mockApi({
      "GET /auth/me": UNAUTHENTICATED,
      "POST /auth/login": problem(401, "invalid_credentials"),
    });
    const user = userEvent.setup();
    renderAt("/login");
    await user.type(await screen.findByLabelText("Benutzername"), "x");
    await user.type(screen.getByLabelText("Passwort"), "y");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("invalid_credentials");
  });

  it("fragt den zweiten Faktor ab", async () => {
    let codeOk = false;
    mockApi({
      "GET /auth/me": UNAUTHENTICATED,
      "POST /auth/login": { status: 200, body: { status: "totp_required", user: null } },
      "POST /auth/login/totp": (body) => {
        if ((body as { code?: string }).code === "123456") {
          codeOk = true;
          return { status: 200, body: { status: "ok", user: ADMIN, remaining_recovery_codes: null } };
        }
        return problem(401, "invalid_credentials", "Der Code ist ungültig.");
      },
      "GET /health": HEALTH_OK,
    });
    const user = userEvent.setup();
    renderAt("/login");
    await user.type(await screen.findByLabelText("Benutzername"), "admin");
    await user.type(screen.getByLabelText("Passwort"), "pw");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));

    const codeField = await screen.findByLabelText("Code aus der Authenticator-App");
    await user.type(codeField, "000000");
    await user.click(screen.getByRole("button", { name: "Bestätigen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Der Code ist ungültig.");

    await user.type(screen.getByLabelText("Code aus der Authenticator-App"), "123456");
    await user.click(screen.getByRole("button", { name: "Bestätigen" }));
    await user.click(await screen.findByRole("link", { name: "Verwaltung" }));
    expect(await screen.findByRole("link", { name: "Benutzer" })).toBeInTheDocument();
    expect(codeOk).toBe(true);
  });

  it("erlaubt einen Wiederherstellungscode", async () => {
    const calls = mockApi({
      "GET /auth/me": UNAUTHENTICATED,
      "POST /auth/login": { status: 200, body: { status: "totp_required", user: null } },
      "POST /auth/login/totp": { status: 200, body: { status: "ok", user: ADMIN, remaining_recovery_codes: 2 } },
      "GET /health": HEALTH_OK,
    });
    const user = userEvent.setup();
    renderAt("/login");
    await user.type(await screen.findByLabelText("Benutzername"), "admin");
    await user.type(screen.getByLabelText("Passwort"), "pw");
    await user.click(screen.getByRole("button", { name: "Anmelden" }));
    await user.click(await screen.findByRole("button", { name: "Wiederherstellungscode verwenden" }));
    await user.type(screen.getByLabelText("Wiederherstellungscode"), "abcd-efgh-jkmn");
    await user.click(screen.getByRole("button", { name: "Bestätigen" }));
    expect(await screen.findByText(/noch 2 übrig/)).toBeInTheDocument();
    expect(calls.find((c) => c.path === "/auth/login/totp")?.body).toEqual({
      recovery_code: "abcd-efgh-jkmn",
    });
  });
});

describe("Pflicht-Passwortwechsel", () => {
  it("erzwingt die Änderung und prüft die Wiederholung", async () => {
    let mustChange = true;
    const calls = mockApi({
      "GET /auth/me": () => ({ status: 200, body: { ...READER, must_change_password: mustChange } }),
      "POST /auth/password": () => {
        mustChange = false;
        return { status: 204 };
      },
      "GET /health": HEALTH_OK,
    });
    const user = userEvent.setup();
    renderAt("/konto");

    expect(await screen.findByRole("heading", { name: "Passwort festlegen" })).toBeInTheDocument();
    await user.type(screen.getByLabelText("Aktuelles Passwort"), "Startpasswort-123");
    await user.type(screen.getByLabelText("Neues Passwort"), "Neues-Langes-Passwort-1");
    await user.type(screen.getByLabelText("Neues Passwort wiederholen"), "Tippfehler-Passwort-1");
    await user.click(screen.getByRole("button", { name: "Passwort ändern" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("stimmen nicht überein");
    expect(calls.some((c) => c.path === "/auth/password")).toBe(false);

    await user.clear(screen.getByLabelText("Neues Passwort wiederholen"));
    await user.type(screen.getByLabelText("Neues Passwort wiederholen"), "Neues-Langes-Passwort-1");
    await user.click(screen.getByRole("button", { name: "Passwort ändern" }));
    expect(await screen.findByRole("heading", { name: "Übersicht" })).toBeInTheDocument();
  });
});

describe("Verwaltung", () => {
  const users = [
    {
      id: "u-admin", username: "admin", display_name: "Admin", role: "admin", is_active: true,
      must_change_password: false, totp_enabled: true, locked: false,
      last_login_at: null, created_at: "2026-12-16T06:00:00Z", version: 1,
    },
  ];

  it("legt einen Benutzer an und zeigt das Startpasswort einmalig", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /users": { status: 200, body: users },
      "POST /users": {
        status: 201,
        body: { user: { ...users[0], id: "u-neu", username: "bert", role: "readonly" }, temporary_password: "TempPw1234567890abcd" },
      },
    });
    const user = userEvent.setup();
    renderAt("/benutzer");

    await user.type(await screen.findByLabelText("Benutzername"), "bert");
    await user.type(screen.getByLabelText("Anzeigename"), "Bert");
    await user.click(screen.getByRole("button", { name: "Anlegen" }));
    expect(await screen.findByText("TempPw1234567890abcd")).toBeInTheDocument();
    expect(calls.find((c) => c.method === "POST" && c.path === "/users")?.body).toEqual({
      username: "bert",
      display_name: "Bert",
      role: "readonly",
      can_reveal_secrets: false,
    });
  });

  it("sendet beim Ändern die Version als If-Match", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /users": {
        status: 200,
        body: [...users, { ...users[0], id: "u-b", username: "bert", role: "readonly", version: 4 }],
      },
      "PATCH /users/u-b": { status: 200, body: {} },
    });
    const user = userEvent.setup();
    renderAt("/benutzer");
    await user.click(await screen.findByRole("button", { name: "Zum Administrator" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH");
    expect(patch?.headers["If-Match"]).toBe('"4"');
    expect(patch?.body).toEqual({ role: "admin" });
  });

  it("leitet Read-only von Verwaltungsseiten weg", async () => {
    mockApi({ "GET /auth/me": { status: 200, body: READER }, "GET /health": HEALTH_OK });
    renderAt("/benutzer");
    expect(await screen.findByRole("heading", { name: "Übersicht" })).toBeInTheDocument();
  });

  it("leitet bei abgelaufener Sitzung zur Anmeldung", async () => {
    let expired = false;
    mockApi({
      "GET /auth/me": () => (expired ? UNAUTHENTICATED : { status: 200, body: ADMIN }),
      "GET /health": HEALTH_OK,
      "GET /audit": () => {
        expired = true;
        return UNAUTHENTICATED;
      },
    });
    renderAt("/audit");
    expect(await screen.findByLabelText("Benutzername")).toBeInTheDocument();
  });
});

describe("Design", () => {
  it("wechselt das Design und speichert die Auswahl", async () => {
    mockApi({ "GET /auth/me": UNAUTHENTICATED });
    const user = userEvent.setup();
    renderAt("/login");
    await user.click(await screen.findByRole("button", { name: "Design: System" }));
    await user.click(screen.getByRole("button", { name: "Design: Hell" }));
    await waitFor(() => expect(document.documentElement.classList.contains("dark")).toBe(true));
    expect(window.localStorage.getItem("nexora.theme")).toBe("dark");
  });
});

describe("Sitzungen", () => {
  const sessions = [
    { id: "s1", created_at: "2026-12-16T06:00:00Z", last_seen_at: "2026-12-16T06:00:00Z", expires_at: "2026-12-16T18:00:00Z", ip: "192.168.10.5", user_agent: "Firefox", current: true },
    { id: "s2", created_at: "2026-12-16T05:00:00Z", last_seen_at: "2026-12-16T05:30:00Z", expires_at: "2026-12-16T17:00:00Z", ip: "192.168.10.9", user_agent: "Handy", current: false },
  ];

  it("meldet beim Beenden der eigenen Sitzung ab", async () => {
    let loggedIn = true;
    const calls = mockApi({
      "GET /auth/me": () => (loggedIn ? { status: 200, body: READER } : UNAUTHENTICATED),
      "GET /auth/sessions": { status: 200, body: sessions },
      "POST /auth/logout": () => {
        loggedIn = false;
        return { status: 204 };
      },
    });
    const user = userEvent.setup();
    renderAt("/konto");
    await user.click(await screen.findByRole("button", { name: "Diese Sitzung beenden und abmelden" }));
    expect(await screen.findByLabelText("Benutzername")).toBeInTheDocument();
    expect(window.location.pathname).toBe("/login");
    expect(calls.some((c) => c.method === "POST" && c.path === "/auth/logout")).toBe(true);
  });

  it("meldet über die Kopfzeile ab", async () => {
    let loggedIn = true;
    mockApi({
      "GET /auth/me": () => (loggedIn ? { status: 200, body: READER } : UNAUTHENTICATED),
      "GET /health": HEALTH_OK,
      "POST /auth/logout": () => {
        loggedIn = false;
        return { status: 204 };
      },
    });
    const user = userEvent.setup();
    renderAt("/");
    await user.click(await screen.findByRole("button", { name: "Abmelden" }));
    expect(await screen.findByLabelText("Benutzername")).toBeInTheDocument();
  });

  it("beendet eine fremde Sitzung ohne Abmeldung", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: READER },
      "GET /auth/sessions": { status: 200, body: sessions },
      "DELETE /auth/sessions/s2": { status: 204 },
    });
    const user = userEvent.setup();
    renderAt("/konto");
    await user.click(await screen.findByRole("button", { name: "Sitzung 192.168.10.9 beenden" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
    expect(calls.some((c) => c.path === "/auth/logout")).toBe(false);
    expect(screen.getByRole("heading", { name: "Mein Konto" })).toBeInTheDocument();
  });
});
