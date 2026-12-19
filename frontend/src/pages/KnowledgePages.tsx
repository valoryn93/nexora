/** Standorte, Dokumentation (Einträge nach Vorlagen) und Vorlagen-Verwaltung. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { api, csrfHeader, errorMessage } from "../api/client";
import { safeHref, type AccessEntry } from "../api/docs";
import { ASSET_TYPE_LABEL, type AssetPage, type Network, type Site } from "../api/inventory";
import {
  FIELD_TYPE_LABEL,
  formatValue,
  linkTarget,
  useSites,
  useTemplates,
  type DocRecord,
  type DocTemplate,
  type FieldDef,
  type FieldType,
} from "../api/knowledge";
import { useAuth } from "../auth/AuthContext";
import CopySecret from "../components/CopySecret";
import Markdown from "../components/Markdown";
import { confirmDialog } from "../components/confirm";
import { useDebounced } from "../components/hooks";
import { Alert, Badge, Button, Card, DetailRow, Field, Select, TextArea, formatDateTime } from "../components/ui";

const LINK = "text-sky-700 underline dark:text-sky-400";

function useAdmin(): boolean {
  return useAuth().me?.role === "admin";
}

// ------------------------------------------------------------------ Standorte

type SiteForm = { name: string; address: string; description: string };

export function SitesPage() {
  const admin = useAdmin();
  const queryClient = useQueryClient();
  const sites = useSites();
  const [form, setForm] = useState<SiteForm | null>(null);
  const [editing, setEditing] = useState<Site | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["sites"] });

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!form) return;
    setError(null);
    const body = {
      name: form.name.trim(),
      address: form.address.trim() || null,
      description: form.description.trim() || null,
    };
    try {
      if (editing) await api.patch(`/sites/${editing.id}`, body, { headers: { "If-Match": `"${editing.version}"` } });
      else await api.post("/sites", body);
      setForm(null);
      setEditing(null);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Standorte</h1>
      <Card
        title="Standorte"
        actions={admin && !form ? <Button variant="secondary" onClick={() => { setEditing(null); setForm({ name: "", address: "", description: "" }); }}>Standort hinzufügen</Button> : undefined}
      >
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
          Standorte ordnen Assets, Netze und Dokumentation, z. B. Wohnhaus und Ferienhaus. Assets und Netze lassen sich
          danach filtern; Berichte führen die Standorte mit auf.
        </p>
        {error && <div className="mb-3"><Alert>{error}</Alert></div>}
        {form && (
          <form onSubmit={submit} aria-label="Standort" className="mb-4 grid items-end gap-3 sm:grid-cols-2">
            <Field label="Name" required maxLength={100} value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            <Field label="Adresse" maxLength={300} value={form.address} onChange={(e) => setForm({ ...form, address: e.target.value })} />
            <TextArea label="Beschreibung" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            <div className="flex gap-2">
              <Button type="submit" disabled={!form.name.trim()}>Speichern</Button>
              <Button variant="secondary" onClick={() => { setForm(null); setEditing(null); }}>Abbrechen</Button>
            </div>
          </form>
        )}
        {sites.data?.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">Noch keine Standorte erfasst.</p>}
        <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
          {sites.data?.map((s) => (
            <li key={s.id} className="flex flex-wrap items-start justify-between gap-2 py-3">
              <div className="min-w-0">
                <p className="font-medium">{s.name}</p>
                {s.address && <p className="text-slate-600 dark:text-slate-400">{s.address}</p>}
                {s.description && <p className="whitespace-pre-wrap text-xs text-slate-500 dark:text-slate-400">{s.description}</p>}
                <p className="mt-1 flex flex-wrap gap-2 text-xs">
                  <Link className={LINK} to={`/assets?standort=${s.id}`}>{s.asset_count} Assets</Link>
                  <Link className={LINK} to={`/netze?standort=${s.id}`}>{s.network_count} Netze</Link>
                  <Link className={LINK} to={`/doku?standort=${s.id}`}>Dokumentation</Link>
                </p>
              </div>
              {admin && (
                <div className="flex gap-1">
                  <Button variant="ghost" size="sm" onClick={() => { setEditing(s); setForm({ name: s.name, address: s.address ?? "", description: s.description ?? "" }); }}>Bearbeiten</Button>
                  <Button variant="ghost" size="sm" onClick={async () => {
                    if (!(await confirmDialog({ title: `Standort ${s.name} entfernen?`, message: "Assets, Netze und Einträge bleiben erhalten; nur die Zuordnung entfällt.", confirmLabel: "Entfernen", danger: true }))) return;
                    try { await api.delete(`/sites/${s.id}`); await refresh(); } catch (err) { setError(errorMessage(err)); }
                  }}>Entfernen</Button>
                </div>
              )}
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}

// ------------------------------------------------------------------ Dokumentation: Übersicht

const ICON: Record<string, string> = {
  alert: "⚠", globe: "🌐", wifi: "📶", mail: "✉", key: "🔑", battery: "🔋", archive: "🗄", book: "📘", user: "👤",
  printer: "🖨", doc: "📄", server: "🖥", phone: "☎", lock: "🔒",
};

const ICON_LABEL: Record<string, string> = {
  alert: "Hinweis", globe: "Internet", wifi: "WLAN", mail: "E-Mail", key: "Schlüssel", battery: "Batterie",
  archive: "Archiv", book: "Anleitung", user: "Person", printer: "Drucker", doc: "Dokument", server: "Server",
  phone: "Telefon", lock: "Schloss",
};

export function templateIcon(icon: string): string {
  return ICON[icon] ?? "📄";
}

export function DocumentationPage() {
  const admin = useAdmin();
  const [params, setParams] = useSearchParams();
  const templates = useTemplates();
  const sites = useSites();
  const templateKey = params.get("vorlage") ?? "";
  const site = params.get("standort") ?? "";
  const [q, setQ] = useState(params.get("q") ?? "");
  const search = useDebounced(q.trim());
  const current = templates.data?.find((t) => t.key === templateKey) ?? null;
  const records = useQuery({
    queryKey: ["doc-records", { template: current?.id, site, search }],
    queryFn: () =>
      api.get<DocRecord[]>("/doc-records", {
        query: { template_id: current?.id, site_id: site, q: search.length >= 2 ? search : undefined },
      }),
    enabled: templates.isSuccess,
  });
  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="text-2xl font-semibold tracking-tight">Dokumentation</h1>
        {admin && (
          <Link
            to={`/doku/neu${current ? `?vorlage=${current.key}` : ""}`}
            className="inline-flex h-10 items-center rounded-lg bg-sky-700 px-4 text-sm font-medium text-white hover:bg-sky-800 dark:bg-sky-600"
          >
            Neuer Eintrag
          </Link>
        )}
      </div>
      <p className="text-sm text-slate-600 dark:text-slate-400">
        Internetzugang, WLAN, Lizenzen, USV, Sicherungskonzept, Software-Anleitungen, Konten und alles, was kein Gerät
        ist. Geheimnisse (Kennwörter, Schlüssel) werden verschlüsselt gespeichert und nie angezeigt.
      </p>
      {templates.error && <Alert>{errorMessage(templates.error)}</Alert>}
      <nav aria-label="Vorlagen" className="flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => setParam("vorlage", "")}
          className={`rounded-lg border px-3 py-1.5 text-sm ${!current ? "border-sky-600 bg-sky-50 font-medium dark:bg-slate-800" : "border-slate-300 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"}`}
        >
          Alle
        </button>
        {templates.data?.map((t) => (
          <button
            key={t.id}
            type="button"
            onClick={() => setParam("vorlage", t.key)}
            aria-pressed={current?.id === t.id}
            className={`rounded-lg border px-3 py-1.5 text-sm ${current?.id === t.id ? "border-sky-600 bg-sky-50 font-medium dark:bg-slate-800" : "border-slate-300 hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"}`}
          >
            <span aria-hidden="true">{templateIcon(t.icon)} </span>
            {t.name} <span className="text-xs text-slate-500">({t.record_count})</span>
          </button>
        ))}
      </nav>
      <div role="search" className="grid gap-3 sm:grid-cols-[2fr_1fr] sm:items-end">
        <Field label="Suche" type="search" hint="Titel und Feldinhalte (ohne Geheimnisse)" value={q} onChange={(e) => setQ(e.target.value)} />
        {(sites.data?.length ?? 0) > 0 && (
          <Select label="Standort" value={site} onChange={(e) => setParam("standort", e.target.value)}>
            <option value="">Alle</option>
            {sites.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select>
        )}
      </div>
      {current?.description && <p className="text-sm text-slate-600 dark:text-slate-400">{current.description}</p>}
      {records.error && <Alert>{errorMessage(records.error)}</Alert>}
      <RecordList records={records.data} showTemplate={!current} empty={records.isSuccess ? (current ? `Noch keine Einträge vom Typ ${current.name}.` : "Noch keine Einträge.") : "Wird geladen …"} />
    </>
  );
}

function RecordList({ records, showTemplate, empty }: { records: DocRecord[] | undefined; showTemplate: boolean; empty: string }) {
  if (!records?.length) return <p className="text-sm text-slate-600 dark:text-slate-400">{empty}</p>;
  return (
    <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
      {records.map((r) => (
        <li key={r.id}>
          <Link to={`/doku/${r.id}`} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 hover:bg-slate-50 dark:hover:bg-slate-900">
            <span className="min-w-0">
              <span className="font-medium">
                <span aria-hidden="true">{templateIcon(r.template.icon)} </span>
                {r.title}
              </span>
              <span className="block text-xs text-slate-500 dark:text-slate-400">
                {[showTemplate ? r.template.name : null, r.site?.name, `geändert ${formatDateTime(r.updated_at)}`].filter(Boolean).join(" · ")}
              </span>
            </span>
            {r.pinned && <Badge tone="warn">Wichtig</Badge>}
          </Link>
        </li>
      ))}
    </ul>
  );
}

/** Einträge, die auf ein Asset verweisen (Reiter „Dokumentation“ am Asset). */
export function LinkedRecords({ assetId }: { assetId: string }) {
  const records = useQuery({
    queryKey: ["doc-records", { asset: assetId }],
    queryFn: () => api.get<DocRecord[]>("/doc-records", { query: { asset_id: assetId } }),
  });
  if (!records.data?.length) return null;
  return (
    <Card title="Verknüpfte Dokumentation">
      <RecordList records={records.data} showTemplate empty="" />
    </Card>
  );
}

/** Angeheftete Einträge („Wichtig“) für die Übersicht. */
export function PinnedCard() {
  const records = useQuery({
    queryKey: ["doc-records", { pinned: true }],
    queryFn: () => api.get<DocRecord[]>("/doc-records", { query: { pinned: "true" } }),
  });
  const templates = useTemplates();
  if (!records.data?.length) return null;
  return (
    <section aria-label="Wichtig" className="rounded-xl border border-amber-300 bg-amber-50/60 p-4 dark:border-amber-900 dark:bg-amber-950/40">
      <h2 className="mb-2 text-lg font-medium">Wichtig</h2>
      <ul className="flex flex-col gap-3">
        {records.data.map((r) => {
          const template = templates.data?.find((t) => t.id === r.template.id);
          const firstText = template?.fields.find((f) => f.type === "markdown" && typeof r.values[f.key] === "string");
          return (
            <li key={r.id} className="text-sm">
              <Link to={`/doku/${r.id}`} className="font-medium hover:underline">{r.title}</Link>
              <span className="ml-2 text-xs text-slate-500">{r.template.name}</span>
              {firstText && (
                <div className="line-clamp-4 text-slate-700 dark:text-slate-300">
                  <Markdown text={String(r.values[firstText.key])} />
                </div>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

// ------------------------------------------------------------------ Eintrag: Ansicht

function FieldValue({ field, record }: { field: FieldDef; record: DocRecord }) {
  const value = record.values[field.key];
  if (field.type === "markdown") return <div className="text-sm"><Markdown text={String(value)} /></div>;
  if (field.type === "url") {
    const href = safeHref(String(value));
    return href ? <a href={href} target="_blank" rel="noopener noreferrer" className={`${LINK} break-all`}>{String(value)}</a> : <span className="break-all font-mono text-xs">{String(value)}</span>;
  }
  if (["asset", "network", "site", "access"].includes(field.type)) {
    const ids = (Array.isArray(value) ? value : [value]).map(String);
    return (
      <span className="flex flex-wrap gap-x-3 gap-y-1">
        {ids.map((id) => {
          const link = record.links[id];
          const to = link ? linkTarget(link.kind, id) : null;
          return to && link ? <Link key={id} to={to} className={LINK}>{link.name}</Link> : <span key={id} className="text-slate-500">(gelöscht)</span>;
        })}
      </span>
    );
  }
  return <span className="whitespace-pre-wrap">{formatValue(field, value, record.links)}</span>;
}

function fileSafe(name: string): string {
  return name.replace(/[^\p{L}\p{N} ._-]/gu, "").trim().slice(0, 60) || "WLAN";
}

function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

/** SVG-Text → PNG (1024 px, weißer Rand), im Browser über ein Canvas gerendert. */
async function svgToPng(svg: string): Promise<Blob> {
  const image = new Image();
  const loaded = new Promise<void>((resolve, reject) => {
    image.onload = () => resolve();
    image.onerror = () => reject(new Error("Der QR-Code ließ sich nicht in ein PNG umwandeln."));
  });
  image.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
  await loaded;
  const size = 1024;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Der Browser kann kein PNG erzeugen.");
  context.fillStyle = "#ffffff";
  context.fillRect(0, 0, size, size);
  context.imageSmoothingEnabled = false;
  context.drawImage(image, 0, 0, size, size);
  return new Promise<Blob>((resolve, reject) =>
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error("PNG konnte nicht erzeugt werden."))), "image/png"),
  );
}

function WifiQr({ recordId, name }: { recordId: string; name: string }) {
  const [svg, setSvg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const show = async () => {
    setError(null);
    try {
      const response = await fetch(`/api/v1/doc-records/${recordId}/wifi-qr`, {
        method: "POST",
        credentials: "same-origin",
        headers: csrfHeader(),
      });
      if (!response.ok) {
        const problem = (await response.json().catch(() => null)) as { detail?: string; title?: string } | null;
        throw new Error(problem?.detail ?? problem?.title ?? `Fehler (HTTP ${response.status})`);
      }
      setSvg(await response.text());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unbekannter Fehler.");
    }
  };
  return (
    <div className="flex flex-col gap-2">
      {svg ? (
        <>
          {/* data:-URL statt blob:, weil die CSP (img-src 'self' data:) blob: nicht erlaubt */}
          <img
            src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`}
            alt="QR-Code zum Verbinden mit dem WLAN"
            className="h-56 w-56 rounded bg-white p-2"
          />
          <div className="flex flex-wrap gap-2">
            <Button
              variant="secondary"
              size="sm"
              onClick={() => saveBlob(new Blob([svg], { type: "image/svg+xml" }), `WLAN-QR ${fileSafe(name)}.svg`)}
            >
              Als SVG herunterladen
            </Button>
            <Button
              variant="secondary"
              size="sm"
              onClick={async () => {
                setError(null);
                try {
                  saveBlob(await svgToPng(svg), `WLAN-QR ${fileSafe(name)}.png`);
                } catch (err) {
                  setError(err instanceof Error ? err.message : "Unbekannter Fehler.");
                }
              }}
            >
              Als PNG herunterladen
            </Button>
            <Button variant="secondary" size="sm" onClick={() => setSvg(null)}>QR-Code ausblenden</Button>
          </div>
        </>
      ) : (
        <Button variant="secondary" className="self-start" onClick={show}>QR-Code zum Verbinden anzeigen</Button>
      )}
      {error && <Alert>{error}</Alert>}
      <p className="text-xs text-slate-500 dark:text-slate-400">Der QR-Code enthält das Kennwort; jeder Abruf steht im Audit-Log.</p>
    </div>
  );
}

export function RecordPage() {
  const { id = "" } = useParams();
  const admin = useAdmin();
  const { me } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const record = useQuery({ queryKey: ["doc-record", id], queryFn: () => api.get<DocRecord>(`/doc-records/${id}`) });
  const templates = useTemplates();
  const [error, setError] = useState<string | null>(null);
  if (record.isPending) return <p className="text-sm">Wird geladen …</p>;
  if (record.error) return <Alert>{errorMessage(record.error)}</Alert>;
  const r = record.data;
  const template = templates.data?.find((t) => t.id === r.template.id);
  const canReveal = me?.can_reveal_secrets === true;

  const togglePin = async () => {
    setError(null);
    try {
      await api.patch(`/doc-records/${r.id}`, { pinned: !r.pinned }, { headers: { "If-Match": `"${r.version}"` } });
      await queryClient.invalidateQueries({ queryKey: ["doc-record", id] });
      await queryClient.invalidateQueries({ queryKey: ["doc-records"] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <>
      <p className="text-sm"><Link to={`/doku?vorlage=${r.template.key}`} className={LINK}>← {r.template.name}</Link></p>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 className="flex flex-wrap items-center gap-2 text-2xl font-semibold tracking-tight">
          <span aria-hidden="true">{templateIcon(r.template.icon)}</span>
          {r.title}
          {r.pinned && <Badge tone="warn">Wichtig</Badge>}
        </h1>
        {admin && (
          <div className="flex flex-wrap gap-2">
            <Button variant="secondary" onClick={togglePin}>{r.pinned ? "Nicht mehr anheften" : "Als wichtig anheften"}</Button>
            <Link to={`/doku/${r.id}/bearbeiten`} className="inline-flex h-10 items-center rounded-lg border border-slate-300 px-4 text-sm font-medium hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">Bearbeiten</Link>
            <Button variant="danger" onClick={async () => {
              if (!(await confirmDialog({ title: `${r.title} löschen?`, message: "Der Eintrag und seine verschlüsselten Geheimnisse werden gelöscht.", confirmLabel: "Löschen", danger: true }))) return;
              try {
                await api.delete(`/doc-records/${r.id}`);
                await queryClient.invalidateQueries({ queryKey: ["doc-records"] });
                await queryClient.invalidateQueries({ queryKey: ["doc-templates"] });
                navigate(`/doku?vorlage=${r.template.key}`);
              } catch (err) {
                setError(errorMessage(err));
              }
            }}>Löschen</Button>
          </div>
        )}
      </div>
      {error && <Alert>{error}</Alert>}
      <Card title={r.template.name}>
        <dl className="divide-y divide-slate-200 dark:divide-slate-800">
          {r.site && <DetailRow label="Standort">{r.site.name}</DetailRow>}
          {template?.fields.map((f) => {
            if (f.type === "secret") {
              if (!r.secrets_set.includes(f.key)) return null;
              return (
                <DetailRow key={f.key} label={f.label}>
                  <span className="inline-flex flex-wrap items-center gap-2">
                    <span className="font-mono tracking-widest text-slate-500">••••••••</span>
                    {canReveal ? (
                      <CopySecret path={`/doc-records/${r.id}/secrets/${f.key}/reveal`} field="value" label={f.label} />
                    ) : (
                      <Badge>verschlüsselt hinterlegt</Badge>
                    )}
                  </span>
                </DetailRow>
              );
            }
            const value = r.values[f.key];
            if (value === undefined || value === null) return null;
            return <DetailRow key={f.key} label={f.label}><FieldValue field={f} record={r} /></DetailRow>;
          })}
          <DetailRow label="Geändert">{formatDateTime(r.updated_at)}</DetailRow>
        </dl>
      </Card>
      {r.template.key === "wlan" && canReveal && r.secrets_set.includes("kennwort") && (
        <Card title="Gäste verbinden"><WifiQr recordId={r.id} name={r.title} /></Card>
      )}
    </>
  );
}

// ------------------------------------------------------------------ Eintrag: Formular

type Lists = {
  assets: AssetPage["items"];
  networks: Network[];
  sites: Site[];
  access: AccessEntry[];
};

function useLists(fields: FieldDef[]): Lists {
  const need = (type: FieldType) => fields.some((f) => f.type === type);
  const assets = useQuery({ queryKey: ["assets", "all"], queryFn: () => api.get<AssetPage>("/assets", { query: { limit: 500 } }), enabled: need("asset") });
  const networks = useQuery({ queryKey: ["networks"], queryFn: () => api.get<Network[]>("/networks"), enabled: need("network") });
  const sites = useSites();
  const access = useQuery({ queryKey: ["access", "all"], queryFn: () => api.get<AccessEntry[]>("/access-refs"), enabled: need("access") });
  return {
    assets: assets.data?.items ?? [],
    networks: networks.data ?? [],
    sites: sites.data ?? [],
    access: access.data ?? [],
  };
}

function MultiAssetPicker({ label, value, onChange, assets, help }: { label: string; value: string[]; onChange: (v: string[]) => void; assets: Lists["assets"]; help?: string | null | undefined }) {
  const chosen = assets.filter((a) => value.includes(a.id));
  return (
    <div className="flex flex-col gap-1">
      <Select
        label={label}
        hint={help ?? "Mehrere möglich"}
        value=""
        onChange={(e) => { if (e.target.value) onChange([...value, e.target.value]); }}
      >
        <option value="">– hinzufügen –</option>
        {assets.filter((a) => !value.includes(a.id)).map((a) => (
          <option key={a.id} value={a.id}>{a.name} ({ASSET_TYPE_LABEL[a.asset_type]})</option>
        ))}
      </Select>
      {chosen.length > 0 && (
        <ul className="flex flex-wrap gap-1" aria-label={`${label}: ausgewählt`}>
          {chosen.map((a) => (
            <li key={a.id}>
              <button
                type="button"
                onClick={() => onChange(value.filter((id) => id !== a.id))}
                className="rounded-full border border-slate-300 px-2 py-0.5 text-xs hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800"
                aria-label={`${a.name} entfernen`}
              >
                {a.name} ✕
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

type SecretState = { value: string; remove: boolean };

function FieldInput({
  field,
  value,
  onChange,
  lists,
  secret,
  onSecret,
  secretSet,
}: {
  field: FieldDef;
  value: unknown;
  onChange: (v: unknown) => void;
  lists: Lists;
  secret: SecretState;
  onSecret: (s: SecretState) => void;
  secretSet: boolean;
}) {
  const label = field.label + (field.required ? " *" : "");
  const hint = field.help ?? undefined;
  const text = typeof value === "string" ? value : value === undefined || value === null ? "" : String(value);
  switch (field.type) {
    case "markdown":
      return (
        <div className="sm:col-span-2">
          <TextArea label={label} rows={6} value={text} onChange={(e) => onChange(e.target.value)} required={field.required} />
          {hint && <p className="mt-1 text-xs text-slate-500">{hint}</p>}
        </div>
      );
    case "number":
      return <Field label={label} hint={hint} type="number" step="any" value={text} onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))} required={field.required} />;
    case "date":
      return <Field label={label} hint={hint ?? (field.expiry ? "Nexora warnt 30 Tage vorher" : undefined)} type="date" value={text} onChange={(e) => onChange(e.target.value)} required={field.required} />;
    case "select":
      return (
        <Select label={label} hint={hint} value={text} onChange={(e) => onChange(e.target.value)} required={field.required}>
          <option value="">– wählen –</option>
          {/* Ein früher gültiger Wert bleibt sichtbar, auch wenn er aus der Vorlage entfernt wurde */}
          {text && !field.options?.includes(text) && <option value={text}>{text}</option>}
          {field.options?.map((o) => <option key={o} value={o}>{o}</option>)}
        </Select>
      );
    case "bool":
      return (
        <label className="flex h-10 items-center gap-2 self-end text-sm">
          <input type="checkbox" className="h-4 w-4" checked={value === true} onChange={(e) => onChange(e.target.checked)} />
          {field.label}
        </label>
      );
    case "asset":
      if (field.multiple) {
        return <MultiAssetPicker label={label} help={hint} value={Array.isArray(value) ? value.map(String) : []} onChange={onChange} assets={lists.assets} />;
      }
      return (
        <Select label={label} hint={hint} value={text} onChange={(e) => onChange(e.target.value)} required={field.required}>
          <option value="">– keines –</option>
          {lists.assets.map((a) => <option key={a.id} value={a.id}>{a.name} ({ASSET_TYPE_LABEL[a.asset_type]})</option>)}
        </Select>
      );
    case "network":
      return (
        <Select label={label} hint={hint} value={text} onChange={(e) => onChange(e.target.value)} required={field.required}>
          <option value="">– keines –</option>
          {lists.networks.map((n) => <option key={n.id} value={n.id}>{n.name} ({n.cidr})</option>)}
        </Select>
      );
    case "site":
      return (
        <Select label={label} hint={hint} value={text} onChange={(e) => onChange(e.target.value)} required={field.required}>
          <option value="">– keiner –</option>
          {lists.sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </Select>
      );
    case "access":
      return (
        <Select label={label} hint={hint} value={text} onChange={(e) => onChange(e.target.value)} required={field.required}>
          <option value="">– keiner –</option>
          {lists.access.map((a) => <option key={a.id} value={a.id}>{a.name}{a.asset ? ` (${a.asset.name})` : ""}</option>)}
        </Select>
      );
    case "secret":
      return (
        <div className="flex flex-col gap-1">
          <Field
            label={field.label}
            type="password"
            autoComplete="new-password"
            value={secret.value}
            onChange={(e) => onSecret({ value: e.target.value, remove: false })}
            hint={secretSet ? "Hinterlegt – leer lassen, um es zu behalten" : hint ?? "Wird verschlüsselt gespeichert"}
          />
          {secretSet && (
            <label className="flex items-center gap-2 text-xs">
              <input type="checkbox" className="h-4 w-4" checked={secret.remove} onChange={(e) => onSecret({ value: "", remove: e.target.checked })} />
              Hinterlegten Wert entfernen
            </label>
          )}
        </div>
      );
    default:
      return <Field label={label} hint={hint} value={text} onChange={(e) => onChange(e.target.value)} required={field.required} maxLength={field.type === "url" ? 500 : 1000} />;
  }
}

function RecordForm({ template, existing }: { template: DocTemplate; existing: DocRecord | null }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const lists = useLists(template.fields);
  const [title, setTitle] = useState(existing?.title ?? "");
  const [siteId, setSiteId] = useState(existing?.site?.id ?? "");
  const [pinned, setPinned] = useState(existing?.pinned ?? false);
  const [values, setValues] = useState<Record<string, unknown>>(existing?.values ?? {});
  const [secrets, setSecrets] = useState<Record<string, SecretState>>({});
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setBusy(true);
    const cleaned: Record<string, unknown> = {};
    for (const f of template.fields) {
      if (f.type === "secret") continue;
      const v = values[f.key];
      if (v === undefined || v === "" || (Array.isArray(v) && v.length === 0)) continue;
      cleaned[f.key] = v;
    }
    const secretBody: Record<string, string | null> = {};
    for (const [key, s] of Object.entries(secrets)) {
      if (s.value) secretBody[key] = s.value;
      else if (s.remove && existing?.secrets_set.includes(key)) secretBody[key] = null;
    }
    const body = { title: title.trim(), site_id: siteId || null, values: cleaned, secrets: secretBody, pinned };
    try {
      const saved = existing
        ? await api.patch<DocRecord>(`/doc-records/${existing.id}`, body, { headers: { "If-Match": `"${existing.version}"` } })
        : await api.post<DocRecord>("/doc-records", { ...body, template_id: template.id });
      await queryClient.invalidateQueries({ queryKey: ["doc-records"] });
      await queryClient.invalidateQueries({ queryKey: ["doc-record", saved.id] });
      await queryClient.invalidateQueries({ queryKey: ["doc-templates"] });
      navigate(`/doku/${saved.id}`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} aria-label={`${template.name} erfassen`} className="flex flex-col gap-4">
      {error && <Alert>{error}</Alert>}
      <div className="grid items-end gap-4 sm:grid-cols-2">
        <Field label="Titel *" required maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} hint="Kurzer Name des Eintrags, z. B. Glasfaser Tatern" />
        {lists.sites.length > 0 && (
          <Select label="Standort" value={siteId} onChange={(e) => setSiteId(e.target.value)}>
            <option value="">– keiner –</option>
            {lists.sites.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
          </Select>
        )}
        {template.fields.map((f) => (
          <FieldInput
            key={f.key}
            field={f}
            value={values[f.key]}
            onChange={(v) => setValues((prev) => ({ ...prev, [f.key]: v }))}
            lists={lists}
            secret={secrets[f.key] ?? { value: "", remove: false }}
            onSecret={(s) => setSecrets((prev) => ({ ...prev, [f.key]: s }))}
            secretSet={existing?.secrets_set.includes(f.key) ?? false}
          />
        ))}
        <label className="flex h-10 items-center gap-2 self-end text-sm">
          <input type="checkbox" className="h-4 w-4" checked={pinned} onChange={(e) => setPinned(e.target.checked)} />
          Als wichtig in der Übersicht anheften
        </label>
      </div>
      <p className="text-xs text-slate-500 dark:text-slate-400">
        Kennwörter gehören in die Geheimnisfelder. In Textfeldern lehnt Nexora offensichtliche Passwörter („Passwort: …“) ab.
      </p>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy || !title.trim()}>{existing ? "Speichern" : "Anlegen"}</Button>
        <Button variant="secondary" onClick={() => navigate(existing ? `/doku/${existing.id}` : `/doku?vorlage=${template.key}`)}>Abbrechen</Button>
      </div>
    </form>
  );
}

export function RecordFormPage() {
  const { id } = useParams();
  const [params] = useSearchParams();
  const templates = useTemplates();
  const record = useQuery({ queryKey: ["doc-record", id], queryFn: () => api.get<DocRecord>(`/doc-records/${id}`), enabled: Boolean(id) });
  const [chosen, setChosen] = useState(params.get("vorlage") ?? "");
  if (templates.isPending || (id && record.isPending)) return <p className="text-sm">Wird geladen …</p>;
  if (templates.error) return <Alert>{errorMessage(templates.error)}</Alert>;
  if (record.error) return <Alert>{errorMessage(record.error)}</Alert>;
  const existing = record.data ?? null;
  const template = existing
    ? templates.data.find((t) => t.id === existing.template.id)
    : templates.data.find((t) => t.key === chosen);
  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">{existing ? `${existing.title} bearbeiten` : "Neuer Eintrag"}</h1>
      {!existing && (
        <div className="max-w-md">
          <Select label="Art" value={chosen} onChange={(e) => setChosen(e.target.value)}>
            <option value="">– wählen –</option>
            {templates.data.map((t) => <option key={t.id} value={t.key}>{t.name}</option>)}
          </Select>
        </div>
      )}
      {template && (
        <Card title={template.name}>
          {template.description && <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">{template.description}</p>}
          <RecordForm key={`${template.id}-${existing?.version ?? "neu"}`} template={template} existing={existing} />
        </Card>
      )}
    </>
  );
}

// ------------------------------------------------------------------ Vorlagen verwalten

type FieldDraft = FieldDef & { optionsText: string; isNew: boolean };

function toDraft(f: FieldDef): FieldDraft {
  return { ...f, optionsText: (f.options ?? []).join("\n"), isNew: false };
}

function keyFrom(label: string, taken: Set<string>): string {
  const base =
    label
      .toLowerCase()
      .replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss")
      .normalize("NFKD").replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "")
      .slice(0, 34) || "feld";
  let key = /^[a-z]/.test(base) ? base : `f_${base}`;
  let n = 2;
  while (taken.has(key)) key = `${base}_${n++}`;
  return key;
}

function TemplateEditor({ template, onDone }: { template: DocTemplate | null; onDone: () => void }) {
  const queryClient = useQueryClient();
  const [name, setName] = useState(template?.name ?? "");
  const [description, setDescription] = useState(template?.description ?? "");
  const [icon, setIcon] = useState(template?.icon ?? "doc");
  const [fields, setFields] = useState<FieldDraft[]>(template?.fields.map(toDraft) ?? []);
  const [error, setError] = useState<string | null>(null);
  const update = (index: number, patch: Partial<FieldDraft>) =>
    setFields((prev) => prev.map((f, i) => (i === index ? { ...f, ...patch } : f)));
  const move = (index: number, delta: number) =>
    setFields((prev) => {
      const next = [...prev];
      const target = index + delta;
      if (target < 0 || target >= next.length) return prev;
      [next[index], next[target]] = [next[target] as FieldDraft, next[index] as FieldDraft];
      return next;
    });

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    const taken = new Set(fields.filter((f) => !f.isNew).map((f) => f.key));
    const defs = fields.map((f) => {
      const key = f.isNew ? keyFrom(f.label, taken) : f.key;
      taken.add(key);
      const def: Record<string, unknown> = { key, label: f.label.trim(), type: f.type, required: f.required };
      if (f.type === "select") def.options = f.optionsText.split("\n").map((o) => o.trim()).filter(Boolean);
      if (f.type === "asset" && f.multiple) def.multiple = true;
      if (f.type === "date" && f.expiry) def.expiry = true;
      if (f.help?.trim()) def.help = f.help.trim();
      return def;
    });
    const body = { name: name.trim(), description: description.trim() || null, icon, fields: defs };
    try {
      if (template) await api.patch(`/doc-templates/${template.id}`, body, { headers: { "If-Match": `"${template.version}"` } });
      else await api.post("/doc-templates", body);
      await queryClient.invalidateQueries({ queryKey: ["doc-templates"] });
      onDone();
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <form onSubmit={submit} aria-label="Vorlage bearbeiten" className="flex flex-col gap-4">
      {error && <Alert>{error}</Alert>}
      <div className="grid items-end gap-3 sm:grid-cols-[2fr_1fr]">
        <Field label="Name" required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} />
        <Select label="Symbol" value={icon} onChange={(e) => setIcon(e.target.value)}>
          {Object.entries(ICON).map(([k, v]) => <option key={k} value={k}>{v} {ICON_LABEL[k] ?? k}</option>)}
        </Select>
      </div>
      <TextArea label="Beschreibung" value={description} onChange={(e) => setDescription(e.target.value)} />
      <h3 className="font-medium">Felder</h3>
      {template && template.record_count > 0 && (
        <Alert kind="info">
          Es gibt {template.record_count === 1 ? "einen Eintrag" : `${template.record_count} Einträge`}. Entfernst Du ein Feld, werden seine Werte (auch Geheimnisse) in allen
          Einträgen gelöscht. Den Typ eines bestehenden Felds kannst Du nicht ändern.
        </Alert>
      )}
      <ol className="flex flex-col gap-3">
        {fields.map((f, i) => (
          <li key={`${f.key}-${i}`} className="rounded-lg border border-slate-200 p-3 dark:border-slate-800">
            <div className="grid items-end gap-3 sm:grid-cols-[2fr_2fr_auto]">
              <Field label="Bezeichnung" required maxLength={80} value={f.label} onChange={(e) => update(i, { label: e.target.value })} />
              <Select label="Typ" value={f.type} disabled={!f.isNew && Boolean(template?.record_count)} onChange={(e) => update(i, { type: e.target.value as FieldType })}>
                {Object.entries(FIELD_TYPE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
              </Select>
              <div className="flex gap-1">
                <Button variant="ghost" size="sm" onClick={() => move(i, -1)} aria-label={`${f.label || "Feld"} nach oben`} disabled={i === 0}>↑</Button>
                <Button variant="ghost" size="sm" onClick={() => move(i, 1)} aria-label={`${f.label || "Feld"} nach unten`} disabled={i === fields.length - 1}>↓</Button>
                <Button variant="ghost" size="sm" onClick={() => setFields((prev) => prev.filter((_, j) => j !== i))} aria-label={`${f.label || "Feld"} entfernen`}>✕</Button>
              </div>
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-4 text-sm">
              {f.type !== "secret" && f.type !== "bool" && (
                <label className="flex items-center gap-2"><input type="checkbox" className="h-4 w-4" checked={f.required} onChange={(e) => update(i, { required: e.target.checked })} />Pflichtfeld</label>
              )}
              {f.type === "asset" && (
                <label className="flex items-center gap-2"><input type="checkbox" className="h-4 w-4" checked={f.multiple ?? false} onChange={(e) => update(i, { multiple: e.target.checked })} />Mehrere Assets</label>
              )}
              {f.type === "date" && (
                <label className="flex items-center gap-2"><input type="checkbox" className="h-4 w-4" checked={f.expiry ?? false} onChange={(e) => update(i, { expiry: e.target.checked })} />Ablaufwarnung (30 Tage vorher)</label>
              )}
            </div>
            {f.type === "select" && (
              <div className="mt-2"><TextArea label="Auswahlwerte (je Zeile einer)" value={f.optionsText} onChange={(e) => update(i, { optionsText: e.target.value })} /></div>
            )}
            <div className="mt-2"><Field label="Hilfetext" maxLength={200} value={f.help ?? ""} onChange={(e) => update(i, { help: e.target.value })} /></div>
          </li>
        ))}
      </ol>
      <div>
        <Button variant="secondary" onClick={() => setFields((prev) => [...prev, { key: "", label: "", type: "text", required: false, optionsText: "", isNew: true }])}>Feld hinzufügen</Button>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={!name.trim() || fields.length === 0 || fields.some((f) => !f.label.trim())}>Speichern</Button>
        <Button variant="secondary" onClick={onDone}>Abbrechen</Button>
      </div>
    </form>
  );
}

export function TemplatesPage() {
  const templates = useTemplates();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<DocTemplate | "new" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const sorted = useMemo(() => templates.data ?? [], [templates.data]);
  let body: ReactNode;
  if (editing) {
    body = (
      <Card title={editing === "new" ? "Neue Vorlage" : `Vorlage ${editing.name}`}>
        <TemplateEditor template={editing === "new" ? null : editing} onDone={() => setEditing(null)} />
      </Card>
    );
  } else {
    body = (
      <Card title="Vorlagen" actions={<Button variant="secondary" onClick={() => setEditing("new")}>Neue Vorlage</Button>}>
        <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
          Vorlagen bestimmen, welche Felder eine Dokumentationsart hat. Die mitgelieferten kannst Du anpassen oder eigene
          anlegen, ohne auf ein Update zu warten.
        </p>
        {error && <div className="mb-3"><Alert>{error}</Alert></div>}
        <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
          {sorted.map((t) => (
            <li key={t.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
              <span>
                <span aria-hidden="true">{templateIcon(t.icon)} </span>
                <span className="font-medium">{t.name}</span>
                <span className="ml-2 text-xs text-slate-500">{t.fields.length} Felder · {t.record_count} Einträge{t.builtin ? " · mitgeliefert" : ""}</span>
              </span>
              <span className="flex gap-1">
                <Button variant="ghost" size="sm" onClick={() => setEditing(t)}>Bearbeiten</Button>
                <Button variant="ghost" size="sm" disabled={t.record_count > 0} title={t.record_count > 0 ? "Erst die Einträge löschen" : undefined} onClick={async () => {
                  if (!(await confirmDialog({ title: `Vorlage ${t.name} löschen?`, confirmLabel: "Löschen", danger: true }))) return;
                  try { await api.delete(`/doc-templates/${t.id}`); await queryClient.invalidateQueries({ queryKey: ["doc-templates"] }); } catch (err) { setError(errorMessage(err)); }
                }}>Löschen</Button>
              </span>
            </li>
          ))}
        </ul>
      </Card>
    );
  }
  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Vorlagen</h1>
      {templates.error && <Alert>{errorMessage(templates.error)}</Alert>}
      {body}
    </>
  );
}

// ------------------------------------------------------------------ Notfallexport

export function EmergencyExportCard() {
  const { me } = useAuth();
  const [open, setOpen] = useState(false);
  const [login, setLogin] = useState("");
  const [passphrase, setPassphrase] = useState("");
  const [repeat, setRepeat] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (me?.role !== "admin") return null;
  const allowed = me.can_reveal_secrets === true;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    setDone(null);
    setBusy(true);
    try {
      const response = await fetch("/api/v1/emergency-export", {
        method: "POST",
        credentials: "same-origin",
        headers: { "Content-Type": "application/json", ...csrfHeader() },
        body: JSON.stringify({ login_password: login, passphrase, passphrase_repeat: repeat }),
      });
      if (!response.ok) {
        const problem = (await response.json().catch(() => null)) as { detail?: string; title?: string; errors?: { msg: string }[] } | null;
        throw new Error(problem?.detail ?? problem?.errors?.map((e) => e.msg).join(" ") ?? problem?.title ?? `Fehler (HTTP ${response.status})`);
      }
      const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "")?.[1] ?? "nexora-notfall.7z";
      const url = URL.createObjectURL(await response.blob());
      const anchor = document.createElement("a");
      anchor.href = url;
      anchor.download = name;
      anchor.click();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      setLogin("");
      setPassphrase("");
      setRepeat("");
      setOpen(false);
      setDone(`${name} wurde heruntergeladen.`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Unbekannter Fehler.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card title="Notfallexport">
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
        Gesamtdokumentation mit allen Passwörtern und Geheimnissen als 7z-Archiv, verschlüsselt mit AES-256 (auch die
        Dateinamen). Für den Fall, dass der Server mit Nexora ausfällt: offline aufbewahren, z. B. auf einem USB-Stick im
        Safe, Passphrase getrennt davon. Öffnen mit 7-Zip, NanaZip, Keka oder p7zip. Jeder Export steht im Audit-Log.
      </p>
      {done && <div className="mb-3"><Alert kind="success">{done}</Alert></div>}
      {!allowed && <Alert kind="info">Dafür brauchst Du das Recht „Passwörter abrufen“ (Verwaltung › Benutzer).</Alert>}
      {allowed && !open && <Button variant="secondary" onClick={() => setOpen(true)}>Notfallexport erstellen …</Button>}
      {allowed && open && (
        <form onSubmit={submit} aria-label="Notfallexport" className="grid items-end gap-3 sm:grid-cols-3">
          <Field label="Dein Anmeldepasswort" type="password" autoComplete="current-password" required value={login} onChange={(e) => setLogin(e.target.value)} />
          <Field label="Passphrase für das Archiv" type="password" autoComplete="new-password" required minLength={12} maxLength={128} value={passphrase} onChange={(e) => setPassphrase(e.target.value)} hint="Mindestens 12 Zeichen, nicht Dein Anmeldepasswort" />
          <Field label="Passphrase wiederholen" type="password" autoComplete="new-password" required value={repeat} onChange={(e) => setRepeat(e.target.value)} />
          {error && <div className="sm:col-span-3"><Alert>{error}</Alert></div>}
          <div className="flex gap-2 sm:col-span-3">
            <Button type="submit" disabled={busy || !login || passphrase.length < 12 || passphrase !== repeat}>{busy ? "Wird erstellt …" : "Archiv herunterladen"}</Button>
            <Button variant="secondary" onClick={() => { setOpen(false); setError(null); }}>Abbrechen</Button>
          </div>
          <p className="text-xs text-slate-500 dark:text-slate-400 sm:col-span-3">Ohne Passphrase lässt sich das Archiv nicht öffnen, auch nicht von Nexora. Bitte gut merken oder sicher notieren.</p>
        </form>
      )}
    </Card>
  );
}
