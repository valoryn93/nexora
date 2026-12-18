/** Globale Suche im Kopf: Assets, Netze, Dienste und Zugänge. Tastenkürzel „/“. */
import { useQuery } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { api } from "../api/client";
import { ASSET_TYPE_LABEL, type AssetType } from "../api/inventory";
import { useDebounced } from "./hooks";

type SearchResult = {
  assets: { id: string; name: string; asset_type: AssetType; primary_address: string | null }[];
  networks: { id: string; name: string; cidr: string }[];
  services: { id: string; name: string; asset_id: string; asset_name: string; url: string | null }[];
  access: { id: string; name: string; asset_id: string | null; asset_name: string | null; username: string | null }[];
  records?: { id: string; title: string; template: string }[];
  sites?: { id: string; name: string }[];
};

type Hit = { key: string; group: string; title: string; detail: string; to: string };

function flatten(r: SearchResult): Hit[] {
  return [
    ...r.assets.map((a) => ({ key: `a-${a.id}`, group: "Assets", title: a.name, detail: [ASSET_TYPE_LABEL[a.asset_type], a.primary_address].filter(Boolean).join(" · "), to: `/assets/${a.id}` })),
    ...r.networks.map((n) => ({ key: `n-${n.id}`, group: "Netze", title: n.name, detail: n.cidr, to: `/netze/${n.id}` })),
    ...r.services.map((s) => ({ key: `s-${s.id}`, group: "Dienste", title: s.name, detail: s.asset_name, to: `/assets/${s.asset_id}?bereich=services` })),
    ...r.access.map((z) => ({
      key: `z-${z.id}`,
      group: "Zugänge",
      title: z.name,
      detail: [z.asset_name ?? "allgemein", z.username].filter(Boolean).join(" · "),
      to: z.asset_id ? `/assets/${z.asset_id}?bereich=services` : "/zugaenge",
    })),
    ...(r.records ?? []).map((d) => ({ key: `d-${d.id}`, group: "Dokumentation", title: d.title, detail: d.template, to: `/doku/${d.id}` })),
    ...(r.sites ?? []).map((x) => ({ key: `o-${x.id}`, group: "Standorte", title: x.name, detail: "Standort", to: `/assets?standort=${x.id}` })),
  ];
}

export default function GlobalSearch() {
  const navigate = useNavigate();
  const input = useRef<HTMLInputElement>(null);
  const listId = useId();
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const term = useDebounced(text.trim(), 200);
  const result = useQuery({
    queryKey: ["search", term],
    queryFn: () => api.get<SearchResult>("/search", { query: { q: term } }),
    enabled: term.length >= 2,
    staleTime: 10_000,
  });
  const hits = term.length >= 2 && result.data ? flatten(result.data) : [];

  // „/“ fokussiert die Suche, sofern nicht gerade in einem Eingabefeld geschrieben wird.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const typing = target && (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName));
      if (e.key === "/" && !typing && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        input.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);

  const go = (hit: Hit) => {
    setOpen(false);
    setText("");
    input.current?.blur();
    navigate(hit.to);
  };

  const showList = open && term.length >= 2;
  return (
    <div className="relative order-last w-full sm:order-none sm:w-72">
      <label htmlFor={`${listId}-input`} className="sr-only">Suche in Nexora</label>
      <input
        ref={input}
        id={`${listId}-input`}
        type="search"
        role="combobox"
        aria-expanded={showList}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={showList && hits[active] ? `${listId}-${hits[active].key}` : undefined}
        placeholder="Suchen …  /"
        autoComplete="off"
        value={text}
        onChange={(e) => { setText(e.target.value); setOpen(true); setActive(0); }}
        onFocus={() => setOpen(true)}
        onBlur={() => window.setTimeout(() => setOpen(false), 150)}
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { e.preventDefault(); setActive((i) => Math.min(i + 1, hits.length - 1)); }
          else if (e.key === "ArrowUp") { e.preventDefault(); setActive((i) => Math.max(i - 1, 0)); }
          else if (e.key === "Enter" && hits[active]) { e.preventDefault(); go(hits[active]); }
          else if (e.key === "Escape") { setOpen(false); input.current?.blur(); }
        }}
        className="h-9 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm focus:border-sky-600 focus:outline-none focus:ring-2 focus:ring-sky-500/30 dark:border-slate-700 dark:bg-slate-900"
      />
      {showList && (
        <ul
          id={listId}
          role="listbox"
          aria-label="Suchergebnisse"
          className="absolute right-0 z-40 mt-1 max-h-96 w-full overflow-y-auto rounded-lg border border-slate-200 bg-white py-1 text-sm shadow-lg sm:w-96 dark:border-slate-700 dark:bg-slate-900"
        >
          {result.isPending && <li className="px-3 py-2 text-slate-500">Suche …</li>}
          {!result.isPending && hits.length === 0 && <li className="px-3 py-2 text-slate-500">Keine Treffer.</li>}
          {hits.map((hit, i) => (
            <li
              key={hit.key}
              id={`${listId}-${hit.key}`}
              role="option"
              aria-selected={i === active}
              onMouseDown={(e) => { e.preventDefault(); go(hit); }}
              onMouseEnter={() => setActive(i)}
              className={`cursor-pointer px-3 py-1.5 ${i === active ? "bg-sky-50 dark:bg-slate-800" : ""}`}
            >
              {(i === 0 || hits[i - 1]?.group !== hit.group) && (
                <span className="mb-0.5 block text-[11px] font-semibold uppercase tracking-wide text-slate-500">{hit.group}</span>
              )}
              <span className="block font-medium">{hit.title}</span>
              {hit.detail && <span className="block text-xs text-slate-600 dark:text-slate-400">{hit.detail}</span>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
