export type HealthStatus = {
  status: "ok" | "degraded";
  database: "ok" | "unavailable";
};

export type HealthResult =
  | { kind: "ok"; data: HealthStatus }
  | { kind: "error"; message: string };

function isHealthStatus(value: unknown): value is HealthStatus {
  if (typeof value !== "object" || value === null) return false;
  const v = value as Record<string, unknown>;
  return (
    (v.status === "ok" || v.status === "degraded") &&
    (v.database === "ok" || v.database === "unavailable")
  );
}

/** Fragt den Health-Endpunkt ab. 503 liefert ebenfalls einen gültigen Status. */
export async function fetchHealth(signal?: AbortSignal): Promise<HealthResult> {
  let response: Response;
  try {
    response = await fetch("/api/v1/health", {
      headers: { Accept: "application/json" },
      ...(signal ? { signal } : {}),
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === "AbortError") throw err;
    return { kind: "error", message: "Die API ist nicht erreichbar." };
  }
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    return { kind: "error", message: `Unerwartete Antwort der API (HTTP ${response.status}).` };
  }
  if (!isHealthStatus(body)) {
    return { kind: "error", message: `Unerwartete Antwort der API (HTTP ${response.status}).` };
  }
  return { kind: "ok", data: body };
}
