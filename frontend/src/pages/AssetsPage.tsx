import { useInfiniteQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { api, errorMessage } from "../api/client";
import {
  ASSET_STATUS_LABEL,
  ASSET_TYPE_LABEL,
  type AssetPage,
  type AssetStatus,
  type AssetType,
} from "../api/inventory";
import { useSites } from "../api/knowledge";
import { useAuth } from "../auth/AuthContext";
import AssetBulkBar from "../components/AssetBulkBar";
import { useDebounced } from "../components/hooks";
import StatusDot from "../components/StatusDot";
import { Alert, Badge, Button, Field, Select, formatDateTime } from "../components/ui";

export function statusTone(status: AssetStatus) {
  return ({ active: "good", inactive: "neutral", missing: "warn", retired: "neutral" } as const)[status];
}

export default function AssetsPage() {
  const { me } = useAuth();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [q, setQ] = useState(params.get("q") ?? "");
  const search = useDebounced(q.trim());
  const typeParam = params.get("typ") ?? "";
  const type = (typeParam in ASSET_TYPE_LABEL ? typeParam : "") as AssetType | "";
  const site = params.get("standort") ?? "";
  const sites = useSites();
  const statusParam = params.get("status") ?? "";
  const status = (statusParam in ASSET_STATUS_LABEL ? statusParam : "") as AssetStatus | "";

  // Filter stehen in der Adresse: zurück aus dem Asset landet man wieder in derselben Ansicht.
  const setFilter = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  const query = useInfiniteQuery({
    queryKey: ["assets", { search, type, status, site }],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) =>
      api.get<AssetPage>("/assets", {
        query: { q: search, asset_type: type, status, site_id: site, limit: 100, cursor: pageParam },
      }),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const items = query.data?.pages.flatMap((p) => p.items) ?? [];
  const isAdmin = me?.role === "admin";

  // Auswahl für die Sammeländerung; ein anderer Filter beginnt mit leerer Auswahl.
  const [selected, setSelected] = useState<Set<string>>(new Set());
  useEffect(() => setSelected(new Set()), [search, type, status, site]);
  const shownIds = items.map((a) => a.id);
  const allSelected = shownIds.length > 0 && shownIds.every((id) => selected.has(id));
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(shownIds));
  const filtered = Boolean(search || type || status || site);
  const hasSites = (sites.data?.length ?? 0) > 0;

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">Assets</h1>
        {me?.role === "admin" && (
          <Link
            to="/assets/neu"
            className="inline-flex h-10 items-center rounded-lg bg-sky-700 px-4 text-sm font-medium text-white hover:bg-sky-800 dark:bg-sky-600"
          >
            Neues Asset
          </Link>
        )}
      </div>
      <div role="search" className={`grid gap-3 sm:items-end ${hasSites ? "sm:grid-cols-[2fr_1fr_1fr_1fr_auto]" : "sm:grid-cols-[2fr_1fr_1fr_auto]"}`}>
        <Field
          label="Suche"
          hint="Name, Funktion, Hostname, IP- oder MAC-Adresse"
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        <Select label="Typ" value={type} onChange={(e) => setFilter("typ", e.target.value)}>
          <option value="">Alle Typen</option>
          {Object.entries(ASSET_TYPE_LABEL).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </Select>
        <Select label="Status" value={status} onChange={(e) => setFilter("status", e.target.value)}>
          <option value="">Alle</option>
          {Object.entries(ASSET_STATUS_LABEL).map(([value, label]) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </Select>
        {hasSites && (
          <Select label="Standort" value={site} onChange={(e) => setFilter("standort", e.target.value)}>
            <option value="">Alle</option>
            {sites.data?.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </Select>
        )}
        {filtered && (
          <Button variant="ghost" onClick={() => { setQ(""); setParams(new URLSearchParams(), { replace: true }); }}>
            Zurücksetzen
          </Button>
        )}
      </div>

      {query.error && <Alert>{errorMessage(query.error)}</Alert>}
      {isAdmin && <AssetBulkBar ids={[...selected]} onClear={() => setSelected(new Set())} />}
      <div className="overflow-x-auto rounded-xl border border-slate-200 dark:border-slate-800">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-xs uppercase tracking-wide text-slate-600 dark:bg-slate-900 dark:text-slate-400">
            <tr>
              {isAdmin && (
                <th scope="col" className="w-8 px-3 py-2">
                  <input
                    type="checkbox"
                    aria-label="Alle angezeigten Assets auswählen"
                    checked={allSelected}
                    onChange={toggleAll}
                    disabled={shownIds.length === 0}
                  />
                </th>
              )}
              <th scope="col" className="w-8 px-3 py-2"><span className="sr-only">Zustand</span></th>
              <th scope="col" className="px-3 py-2">Name</th>
              <th scope="col" className="hidden px-3 py-2 sm:table-cell">Typ</th>
              <th scope="col" className="px-3 py-2">IP-Adresse</th>
              <th scope="col" className="hidden px-3 py-2 md:table-cell">Betriebssystem</th>
              <th scope="col" className="hidden px-3 py-2 lg:table-cell">Läuft auf</th>
              <th scope="col" className="hidden px-3 py-2 lg:table-cell">Zuletzt gesehen</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
            {items.map((a) => (
              <tr
                key={a.id}
                className="cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-900"
                onClick={() => navigate(`/assets/${a.id}`)}
              >
                {isAdmin && (
                  <td className="px-3 py-2" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="checkbox"
                      aria-label={`${a.name} auswählen`}
                      checked={selected.has(a.id)}
                      onChange={() => toggle(a.id)}
                    />
                  </td>
                )}
                <td className="px-3 py-2"><StatusDot health={a.health ?? "unknown"} /></td>
                <td className="px-3 py-2">
                  <Link to={`/assets/${a.id}`} className="font-medium hover:underline" onClick={(e) => e.stopPropagation()}>
                    {a.name}
                  </Link>
                  {(a.status !== "active" || a.tags.length > 0) && (
                    <span className="ml-2 inline-flex flex-wrap gap-1 align-middle">
                      {a.status !== "active" && <Badge tone={statusTone(a.status)}>{ASSET_STATUS_LABEL[a.status]}</Badge>}
                      {a.tags.map((t) => <Badge key={t} tone="info">{t}</Badge>)}
                    </span>
                  )}
                  {(a.role || (a.hostname && a.hostname !== a.name)) && (
                    <span className="block text-xs text-slate-500 dark:text-slate-400">
                      {[a.role, a.hostname !== a.name ? a.hostname : null, a.site_name].filter(Boolean).join(" · ")}
                    </span>
                  )}
                </td>
                <td className="hidden px-3 py-2 text-slate-700 sm:table-cell dark:text-slate-300">{ASSET_TYPE_LABEL[a.asset_type]}</td>
                <td className="px-3 py-2 font-mono text-xs">{a.primary_address ?? "–"}</td>
                <td className="hidden px-3 py-2 text-slate-700 md:table-cell dark:text-slate-300">{a.os ?? "–"}</td>
                <td className="hidden px-3 py-2 text-slate-700 lg:table-cell dark:text-slate-300">
                  {a.parent_id && a.parent_name ? (
                    <Link to={`/assets/${a.parent_id}`} className="hover:underline" onClick={(e) => e.stopPropagation()}>{a.parent_name}</Link>
                  ) : "–"}
                  {a.connected_to_id && a.connected_to_name && (
                    <span className="block text-xs text-slate-500 dark:text-slate-400">
                      über{" "}
                      <Link to={`/assets/${a.connected_to_id}`} className="hover:underline" onClick={(e) => e.stopPropagation()}>{a.connected_to_name}</Link>
                    </span>
                  )}
                </td>
                <td className="hidden px-3 py-2 text-xs text-slate-600 lg:table-cell dark:text-slate-400">{formatDateTime(a.last_seen_at)}</td>
              </tr>
            ))}
            {!query.isPending && items.length === 0 && (
              <tr>
                <td colSpan={isAdmin ? 8 : 7} className="px-4 py-6 text-sm text-slate-600">
                  {filtered ? "Keine Assets passen zu diesem Filter." : "Noch keine Assets. Lege eines an oder richte eine Discovery-Quelle ein."}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      {query.hasNextPage && (
        <Button variant="secondary" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
          Weitere laden
        </Button>
      )}
    </>
  );
}
