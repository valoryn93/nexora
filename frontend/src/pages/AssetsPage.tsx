import { useInfiniteQuery } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { api, errorMessage } from "../api/client";
import {
  ASSET_STATUS_LABEL,
  ASSET_TYPE_LABEL,
  type AssetPage,
  type AssetStatus,
  type AssetType,
} from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, Field, Select } from "../components/ui";

export function statusTone(status: AssetStatus) {
  return ({ active: "good", inactive: "neutral", missing: "warn", retired: "neutral" } as const)[status];
}

export default function AssetsPage() {
  const { me } = useAuth();
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [type, setType] = useState<AssetType | "">("");
  const [params] = useSearchParams();
  const initialStatus = params.get("status") ?? "";
  const [status, setStatus] = useState<AssetStatus | "">(
    initialStatus in ASSET_STATUS_LABEL ? (initialStatus as AssetStatus) : "",
  );

  const query = useInfiniteQuery({
    queryKey: ["assets", { search, type, status }],
    initialPageParam: undefined as string | undefined,
    queryFn: ({ pageParam }) =>
      api.get<AssetPage>("/assets", {
        query: { q: search, asset_type: type, status, limit: 100, cursor: pageParam },
      }),
    getNextPageParam: (last) => last.next_cursor ?? undefined,
  });
  const items = query.data?.pages.flatMap((p) => p.items) ?? [];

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
      <Card title="Suche und Filter">
        <form
          className="grid gap-3 sm:grid-cols-4 sm:items-end"
          onSubmit={(e) => {
            e.preventDefault();
            setSearch(q.trim());
          }}
          role="search"
        >
          <Field
            label="Suche"
            hint="Name, Hostname, IP- oder MAC-Adresse"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <Select label="Typ" value={type} onChange={(e) => setType(e.target.value as AssetType | "")}>
            <option value="">Alle Typen</option>
            {Object.entries(ASSET_TYPE_LABEL).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
          <Select label="Status" value={status} onChange={(e) => setStatus(e.target.value as AssetStatus | "")}>
            <option value="">Alle</option>
            {Object.entries(ASSET_STATUS_LABEL).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </Select>
          <Button type="submit">Suchen</Button>
        </form>
      </Card>

      {query.error && <Alert>{errorMessage(query.error)}</Alert>}
      <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
        {items.map((a) => (
          <li key={a.id}>
            <Link to={`/assets/${a.id}`} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 hover:bg-slate-50 dark:hover:bg-slate-900">
              <div>
                <p className="font-medium">{a.name}</p>
                <p className="text-sm text-slate-600 dark:text-slate-400">
                  {ASSET_TYPE_LABEL[a.asset_type]}
                  {a.hostname && ` · ${a.hostname}`}
                  {a.location && ` · ${a.location}`}
                </p>
              </div>
              <div className="flex flex-wrap gap-1">
                {a.tags.map((t) => (
                  <Badge key={t} tone="info">{t}</Badge>
                ))}
                <Badge tone={statusTone(a.status)}>{ASSET_STATUS_LABEL[a.status]}</Badge>
              </div>
            </Link>
          </li>
        ))}
        {!query.isPending && items.length === 0 && (
          <li className="px-4 py-6 text-sm text-slate-600">Keine Assets gefunden.</li>
        )}
      </ul>
      {query.hasNextPage && (
        <Button variant="secondary" onClick={() => query.fetchNextPage()} disabled={query.isFetchingNextPage}>
          Weitere laden
        </Button>
      )}
    </>
  );
}
