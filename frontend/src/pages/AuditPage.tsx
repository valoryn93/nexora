import { useInfiniteQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api, errorMessage } from "../api/client";
import type { AuditPage as AuditPageData } from "../api/types";
import { Alert, Button, Card, formatDateTime } from "../components/ui";

const ACTIONS: Record<string, string> = {
  "auth.login": "Anmeldung",
  "auth.login_failed": "Anmeldung fehlgeschlagen",
  "auth.account_locked": "Konto gesperrt",
  "auth.logout": "Abmeldung",
  "auth.password_verified": "Passwort geprüft (2FA ausstehend)",
  "auth.password_changed": "Passwort geändert",
  "auth.password_change_failed": "Passwortänderung fehlgeschlagen",
  "auth.totp_setup_started": "2FA-Einrichtung gestartet",
  "auth.totp_enabled": "2FA aktiviert",
  "auth.totp_disabled": "2FA deaktiviert",
  "auth.recovery_code_used": "Wiederherstellungscode verwendet",
  "auth.recovery_codes_regenerated": "Wiederherstellungscodes erneuert",
  "auth.session_revoked": "Sitzung beendet",
  "user.created": "Benutzer angelegt",
  "user.updated": "Benutzer geändert",
  "user.deleted": "Benutzer gelöscht",
  "user.password_reset": "Passwort zurückgesetzt",
  "user.totp_reset": "2FA zurückgesetzt",
};

export default function AuditPage() {
  const [action, setAction] = useState("");
  const query = useInfiniteQuery({
    queryKey: ["audit", action],
    initialPageParam: undefined as number | undefined,
    queryFn: ({ pageParam }) =>
      api.get<AuditPageData>("/audit", {
        query: { limit: 50, before_id: pageParam, action: action || undefined },
      }),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const items = query.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Audit-Log</h1>
      <Card
        title="Ereignisse"
        actions={
          <label className="flex items-center gap-2 text-sm">
            Filter
            <select
              value={action}
              onChange={(e) => setAction(e.target.value)}
              className="h-10 rounded-lg border border-slate-300 bg-white px-2 text-sm dark:border-slate-700 dark:bg-slate-900"
            >
              <option value="">Alle</option>
              {Object.entries(ACTIONS).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        }
      >
        {query.error && <Alert>{errorMessage(query.error)}</Alert>}
        <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
          {items.map((e) => (
            <li key={e.id} className="flex flex-col gap-0.5 py-2 sm:flex-row sm:gap-4">
              <span className="shrink-0 text-slate-600 tabular-nums sm:w-36 dark:text-slate-400">
                {formatDateTime(e.occurred_at)}
              </span>
              <span className="font-medium sm:w-64">{ACTIONS[e.action] ?? e.action}</span>
              <span className="text-slate-600 dark:text-slate-400">
                {e.username ?? "–"}
                {e.ip && ` · ${e.ip}`}
                {typeof e.details.username === "string" && ` · Ziel: ${e.details.username}`}
                {typeof e.details.reason === "string" && ` · Grund: ${e.details.reason}`}
              </span>
            </li>
          ))}
        </ul>
        {items.length === 0 && !query.isPending && (
          <p className="py-3 text-sm text-slate-600">Keine Einträge.</p>
        )}
        {query.hasNextPage && (
          <div className="mt-4">
            <Button
              variant="secondary"
              onClick={() => query.fetchNextPage()}
              disabled={query.isFetchingNextPage}
            >
              Ältere laden
            </Button>
          </div>
        )}
      </Card>
    </>
  );
}
