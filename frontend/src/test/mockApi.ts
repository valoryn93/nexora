import { vi } from "vitest";

export type MockResponse = { status: number; body?: unknown };
export type Handler = (body: unknown, init: RequestInit) => MockResponse;
export type Call = { method: string; path: string; body: unknown; headers: Record<string, string> };

/** Ersetzt fetch durch eine Tabelle "METHODE /pfad" → Antwort. */
export function mockApi(routes: Record<string, Handler | MockResponse>) {
  const calls: Call[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init: RequestInit = {}) => {
      const method = (init.method ?? "GET").toUpperCase();
      const path = input.replace(/^\/api\/v1/, "").split("?")[0] ?? "";
      const body = typeof init.body === "string" ? JSON.parse(init.body) : undefined;
      calls.push({ method, path, body, headers: (init.headers ?? {}) as Record<string, string> });
      const route = routes[`${method} ${path}`];
      if (!route) {
        return new Response(
          JSON.stringify({ status: 404, code: "not_found", title: "Nicht gefunden" }),
          { status: 404, headers: { "Content-Type": "application/problem+json" } },
        );
      }
      const result = typeof route === "function" ? route(body, init) : route;
      if (result.status === 204) return new Response(null, { status: 204 });
      return new Response(JSON.stringify("body" in result ? result.body : {}), {
        status: result.status,
        headers: { "Content-Type": "application/json" },
      });
    }),
  );
  return calls;
}

export const problem = (status: number, code: string, detail?: string): MockResponse => ({
  status,
  body: { status, code, title: code, ...(detail ? { detail } : {}) },
});

export const ADMIN = {
  id: "u-admin",
  username: "admin",
  display_name: "Admin",
  role: "admin",
  must_change_password: false,
  totp_enabled: true,
} as const;

export const READER = { ...ADMIN, id: "u-leser", username: "leser", display_name: "Leser", role: "readonly" } as const;

export const HEALTH_OK: MockResponse = { status: 200, body: { status: "ok", database: "ok" } };
export const UNAUTHENTICATED = problem(401, "unauthenticated");
