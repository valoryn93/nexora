import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import App, { createQueryClient } from "../App";
import { ADMIN, mockApi, problem } from "../test/mockApi";

function renderAt(path: string) {
  window.history.pushState({}, "", path);
  return render(<App client={createQueryClient()} />);
}

beforeEach(() => {
  document.cookie = "__Host-nexora_csrf=t; Secure; Path=/";
});
afterEach(() => vi.unstubAllGlobals());

const adminUser = {
  id: "u-admin", username: "admin", display_name: "Admin", role: "admin", is_active: true,
  must_change_password: false, totp_enabled: true, can_reveal_secrets: false, locked: false,
  last_login_at: null, created_at: "2026-12-16T06:00:00Z", version: 4,
};

describe("Benutzer", () => {
  it("benennt den Administrator um", async () => {
    const calls = mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /users": { status: 200, body: [adminUser] },
      "PATCH /users/u-admin": { status: 200, body: { ...adminUser, username: "chef", version: 5 } },
    });
    const user = userEvent.setup();
    renderAt("/benutzer");
    await user.click(await screen.findByRole("button", { name: "Namen ändern" }));
    const form = screen.getByRole("form", { name: "Namen von admin ändern" });
    const name = within(form).getByLabelText("Benutzername");
    await user.clear(name);
    await user.type(name, "Chef");
    await user.click(within(form).getByRole("button", { name: "Speichern" }));
    await vi.waitFor(() => expect(calls.some((c) => c.method === "PATCH")).toBe(true));
    const patch = calls.find((c) => c.method === "PATCH");
    // Nur geänderte Felder werden gesendet, mit Versionsprüfung
    expect(patch?.body).toEqual({ username: "Chef" });
    expect(patch?.headers["If-Match"]).toBe('"4"');
    await vi.waitFor(() => expect(screen.queryByRole("form", { name: "Namen von admin ändern" })).not.toBeInTheDocument());
  });

  it("lässt das Formular bei einem vergebenen Namen offen und zeigt den Fehler", async () => {
    mockApi({
      "GET /auth/me": { status: 200, body: ADMIN },
      "GET /users": { status: 200, body: [adminUser] },
      "PATCH /users/u-admin": problem(409, "conflict", "Der Benutzername ist bereits vergeben."),
    });
    const user = userEvent.setup();
    renderAt("/benutzer");
    await user.click(await screen.findByRole("button", { name: "Namen ändern" }));
    const form = screen.getByRole("form", { name: "Namen von admin ändern" });
    const name = within(form).getByLabelText("Benutzername");
    await user.clear(name);
    await user.type(name, "bert");
    await user.click(within(form).getByRole("button", { name: "Speichern" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("bereits vergeben");
    expect(screen.getByRole("form", { name: "Namen von admin ändern" })).toBeInTheDocument();
  });
});
