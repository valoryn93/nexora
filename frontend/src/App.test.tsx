import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import App from "./App";

function mockFetch(impl: () => Promise<Response>) {
  vi.stubGlobal("fetch", vi.fn(impl));
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  document.documentElement.classList.remove("dark");
});

describe("App", () => {
  it("zeigt einen gesunden Status", async () => {
    mockFetch(async () => jsonResponse({ status: "ok", database: "ok" }));
    render(<App />);
    expect(await screen.findByText("Betriebsbereit")).toBeInTheDocument();
    expect(screen.getByText("Verbunden")).toBeInTheDocument();
  });

  it("zeigt einen eingeschränkten Status bei HTTP 503", async () => {
    mockFetch(async () => jsonResponse({ status: "degraded", database: "unavailable" }, 503));
    render(<App />);
    expect(await screen.findByText("Eingeschränkt")).toBeInTheDocument();
    expect(screen.getByText("Nicht erreichbar")).toBeInTheDocument();
  });

  it("meldet eine nicht erreichbare API", async () => {
    mockFetch(async () => {
      throw new TypeError("Failed to fetch");
    });
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("nicht erreichbar");
  });

  it("meldet eine unerwartete Antwort", async () => {
    mockFetch(async () => new Response("<html>Bad Gateway</html>", { status: 502 }));
    render(<App />);
    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 502");
  });

  it("wechselt das Design und speichert die Auswahl", async () => {
    mockFetch(async () => jsonResponse({ status: "ok", database: "ok" }));
    const user = userEvent.setup();
    render(<App />);
    const button = screen.getByRole("button", { name: "Design: System" });
    await user.click(button);
    expect(screen.getByRole("button", { name: "Design: Hell" })).toBeInTheDocument();
    expect(document.documentElement.classList.contains("dark")).toBe(false);
    await user.click(screen.getByRole("button", { name: "Design: Hell" }));
    await waitFor(() => expect(document.documentElement.classList.contains("dark")).toBe(true));
    expect(window.localStorage.getItem("nexora.theme")).toBe("dark");
  });

  it("lädt den Status erneut", async () => {
    const fetchMock = vi.fn(async () => jsonResponse({ status: "ok", database: "ok" }));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<App />);
    await screen.findByText("Betriebsbereit");
    await user.click(screen.getByRole("button", { name: "Aktualisieren" }));
    await waitFor(() => expect(fetchMock.mock.calls.length).toBeGreaterThanOrEqual(2));
  });
});
