import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, errorMessage, readCookie } from "./client";
import { mockApi, problem } from "../test/mockApi";

afterEach(() => vi.unstubAllGlobals());

describe("API-Client", () => {
  it("liest Cookies", () => {
    document.cookie = "a=1";
    document.cookie = "__Host-nexora_csrf=abc%3D; Secure; Path=/";
    expect(readCookie("__Host-nexora_csrf")).toBe("abc=");
    expect(readCookie("fehlt")).toBeUndefined();
  });

  it("wandelt Problem-JSON in ApiError", async () => {
    mockApi({ "GET /x": problem(409, "conflict", "Schon vorhanden") });
    const err = await api.get("/x").catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(409);
    expect(errorMessage(err)).toBe("Schon vorhanden");
  });

  it("fasst Feldfehler zusammen", async () => {
    mockApi({
      "POST /x": {
        status: 422,
        body: { status: 422, code: "validation_failed", title: "Ungültig", errors: [{ loc: ["body"], msg: "Feld fehlt", type: "missing" }] },
      },
    });
    const err = await api.post("/x", {}).catch((e: unknown) => e);
    expect(errorMessage(err)).toBe("Feld fehlt");
  });

  it("meldet Netzwerkfehler verständlich", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("Failed to fetch"); }));
    const err = await api.get("/x").catch((e: unknown) => e);
    expect((err as ApiError).code).toBe("network_error");
  });

  it("sendet Query-Parameter ohne leere Werte", async () => {
    const calls = mockApi({ "GET /audit": { status: 200, body: { items: [] } } });
    await api.get("/audit", { query: { limit: 5, action: "", before_id: undefined } });
    expect(calls[0]?.path).toBe("/audit");
    const fetchMock = vi.mocked(fetch);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/audit?limit=5");
  });

  it("liefert bei 204 undefined", async () => {
    mockApi({ "DELETE /x": { status: 204 } });
    await expect(api.delete("/x")).resolves.toBeUndefined();
  });

  it("ersetzt fremde Fehlerseiten", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>502</html>", { status: 502 })));
    const err = await api.get("/x").catch((e: unknown) => e);
    expect(errorMessage(err)).toContain("502");
  });
});
