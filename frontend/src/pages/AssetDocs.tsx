/** Dokumentation, Dienste und Zugangsreferenzen – am Asset und als Gesamtliste. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { api, errorMessage } from "../api/client";
import {
  ACCESS_CATEGORY_LABEL,
  safeHref,
  type AccessCategory,
  type AccessEntry,
  type AssetDocument,
  type ServiceEntry,
} from "../api/docs";
import CopySecret from "../components/CopySecret";
import { ASSET_TYPE_LABEL, type AssetDetail, type AssetPage, type AssetType } from "../api/inventory";
import { useDebounced } from "../components/hooks";
import { useAuth } from "../auth/AuthContext";
import Markdown from "../components/Markdown";
import { Alert, Badge, Button, Card, DetailRow, Field, Select, TextArea, formatDateTime } from "../components/ui";
import { confirmDialog } from "../components/confirm";

function Url({ url }: { url: string | null }) {
  const href = safeHref(url);
  if (!url) return <>–</>;
  return href ? (
    <a href={href} target="_blank" rel="noopener noreferrer" className="break-all text-sky-700 underline dark:text-sky-400">{url}</a>
  ) : (
    <span className="break-all font-mono text-xs">{url}</span>
  );
}

function AssetPicker({ value, onChange, optional }: { value: string; onChange: (v: string) => void; optional?: boolean }) {
  const assets = useQuery({ queryKey: ["assets", "all"], queryFn: () => api.get<AssetPage>("/assets", { query: { limit: 500 } }) });
  return (
    <Select label="Asset" value={value} onChange={(e) => onChange(e.target.value)}>
      <option value="">{optional ? "– allgemein –" : "– wählen –"}</option>
      {assets.data?.items.map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
    </Select>
  );
}

// ------------------------------------------------------------------ Dokumentation

export function DocTab({ assetId, admin }: { assetId: string; admin: boolean }) {
  const queryClient = useQueryClient();
  const doc = useQuery({ queryKey: ["doc", assetId], queryFn: () => api.get<AssetDocument>(`/assets/${assetId}/doc`) });
  const [draft, setDraft] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  if (doc.isPending) return <p className="text-sm">Wird geladen …</p>;
  if (doc.error) return <Alert>{errorMessage(doc.error)}</Alert>;
  const data = doc.data;

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    try {
      await api.put(`/assets/${assetId}/doc`, { content: draft ?? "" }, { headers: { "If-Match": `"${data.version}"` } });
      await queryClient.invalidateQueries({ queryKey: ["doc", assetId] });
      setDraft(null);
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  if (draft !== null) {
    return (
      <Card title="Dokumentation bearbeiten">
        {error && <div className="mb-3"><Alert>{error}</Alert></div>}
        <form onSubmit={save} className="flex flex-col gap-3">
          <TextArea label="Text (Markdown)" rows={18} value={draft} onChange={(e) => setDraft(e.target.value)} className="font-mono" />
          <p className="text-xs text-slate-600 dark:text-slate-400">
            Markdown: # Überschrift, **fett**, - Liste, [Link](https://…), Tabellen. HTML und Bilder werden nicht angezeigt.
            Keine Passwörter eintragen.
          </p>
          <div className="flex gap-2">
            <Button type="submit">Speichern</Button>
            <Button variant="secondary" onClick={() => setDraft(null)}>Abbrechen</Button>
          </div>
        </form>
      </Card>
    );
  }
  return (
    <Card
      title="Dokumentation"
      actions={admin ? <Button variant="secondary" onClick={() => setDraft(data.content)}>Bearbeiten</Button> : undefined}
    >
      {data.content ? <Markdown text={data.content} /> : <p className="text-sm text-slate-600 dark:text-slate-400">Noch keine Dokumentation.</p>}
      {data.updated_at && <p className="mt-3 text-xs text-slate-600 dark:text-slate-400">Zuletzt geändert: {formatDateTime(data.updated_at)}</p>}
    </Card>
  );
}

// ------------------------------------------------------------------ Dienste

type ServiceForm = { asset_id: string; name: string; url: string; port: string; protocol: string; description: string };
const EMPTY_SERVICE: ServiceForm = { asset_id: "", name: "", url: "", port: "", protocol: "", description: "" };

export function ServicesCard({ assetId, admin }: { assetId?: string; admin: boolean }) {
  const queryClient = useQueryClient();
  const services = useQuery({
    queryKey: ["services", assetId ?? "all"],
    queryFn: () => api.get<ServiceEntry[]>("/services", assetId ? { query: { asset_id: assetId } } : undefined),
  });
  const [form, setForm] = useState<ServiceForm | null>(null);
  const [editing, setEditing] = useState<ServiceEntry | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["services"] });

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!form) return;
    setError(null);
    const port = form.port.trim() ? Number(form.port) : null;
    const body = {
      name: form.name.trim(),
      url: form.url.trim() || null,
      port: port !== null && Number.isInteger(port) ? port : port === null ? null : -1,
      protocol: form.protocol || null,
      description: form.description.trim() || null,
    };
    try {
      if (editing) {
        await api.patch(`/services/${editing.id}`, body, { headers: { "If-Match": `"${editing.version}"` } });
      } else {
        await api.post("/services", { ...body, asset_id: assetId ?? form.asset_id });
      }
      setForm(null);
      setEditing(null);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <Card
      title="Dienste"
      actions={admin && !form ? <Button variant="secondary" onClick={() => { setEditing(null); setForm(EMPTY_SERVICE); }}>Dienst hinzufügen</Button> : undefined}
    >
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      {form && (
        <form onSubmit={submit} aria-label="Dienst" className="mb-4 grid gap-3 sm:grid-cols-2 items-end">
          {!assetId && !editing && <AssetPicker value={form.asset_id} onChange={(v) => setForm({ ...form, asset_id: v })} />}
          <Field label="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
          <Field label="Adresse" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} hint="z. B. https://cloud.lan" />
          <Field label="Port" type="number" min={1} max={65535} value={form.port} onChange={(e) => setForm({ ...form, port: e.target.value })} />
          <Select label="Protokoll" value={form.protocol} onChange={(e) => setForm({ ...form, protocol: e.target.value })}>
            <option value="">–</option>
            <option value="https">HTTPS</option>
            <option value="http">HTTP</option>
            <option value="tcp">TCP</option>
            <option value="udp">UDP</option>
          </Select>
          <TextArea label="Beschreibung" value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
          <div className="flex items-end gap-2">
            <Button type="submit" disabled={!form.name.trim() || (!assetId && !editing && !form.asset_id)}>Speichern</Button>
            <Button variant="secondary" onClick={() => { setForm(null); setEditing(null); }}>Abbrechen</Button>
          </div>
        </form>
      )}
      {services.data?.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">Keine Dienste erfasst.</p>}
      <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
        {services.data?.map((s) => (
          <li key={s.id} className="flex flex-wrap items-start justify-between gap-2 py-2">
            <div className="min-w-0">
              <p className="font-medium">
                {s.name}
                {s.protocol && <span className="ml-2"><Badge>{s.protocol.toUpperCase()}{s.port ? ` ${s.port}` : ""}</Badge></span>}
              </p>
              {!assetId && <p className="text-xs"><Link to={`/assets/${s.asset.id}`} className="text-sky-700 underline dark:text-sky-400">{s.asset.name}</Link></p>}
              {s.url && <p><Url url={s.url} /></p>}
              {s.description && <p className="text-slate-600 dark:text-slate-400">{s.description}</p>}
            </div>
            {admin && (
              <div className="flex gap-1">
                <Button variant="ghost" size="sm" onClick={() => {
                  setEditing(s);
                  setForm({ asset_id: s.asset.id, name: s.name, url: s.url ?? "", port: s.port ? String(s.port) : "", protocol: s.protocol ?? "", description: s.description ?? "" });
                }}>Bearbeiten</Button>
                <Button variant="ghost" size="sm" onClick={async () => {
                  if (!(await confirmDialog({ title: `Dienst ${s.name} entfernen?`, confirmLabel: "Entfernen", danger: true }))) return;
                  try { await api.delete(`/services/${s.id}`); await refresh(); } catch (err) { setError(errorMessage(err)); }
                }}>Entfernen</Button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

// ------------------------------------------------------------------ Zugangsreferenzen

type AccessForm = {
  asset_id: string;
  name: string;
  username: string;
  url: string;
  storage_location: string;
  notes: string;
  password: string;
  remove_password: boolean;
  category: AccessCategory;
};
const EMPTY_ACCESS: AccessForm = { asset_id: "", name: "", username: "", url: "", storage_location: "", notes: "", password: "", remove_password: false, category: "other" };

/** Weiteres Geheimnis (PIN, Wiederherstellungsschlüssel …) zu einem Zugang hinzufügen. */
function AddExtraSecret({ access, onDone }: { access: AccessEntry; onDone: () => Promise<void> }) {
  const [label, setLabel] = useState("");
  const [value, setValue] = useState("");
  const [error, setError] = useState<string | null>(null);
  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    try {
      await api.post(`/access-refs/${access.id}/secrets`, { label: label.trim(), value });
      setLabel("");
      setValue("");
      await onDone();
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  return (
    <form onSubmit={submit} aria-label={`Weiteres Geheimnis für ${access.name}`} className="mt-2 grid gap-2 sm:grid-cols-3 items-end">
      <Field label="Bezeichnung" value={label} onChange={(e) => setLabel(e.target.value)} hint="z. B. PIN, Wiederherstellungsschlüssel" required />
      <Field label="Wert" type="password" autoComplete="new-password" value={value} onChange={(e) => setValue(e.target.value)} required />
      <Button type="submit" variant="secondary" disabled={!label.trim() || !value}>Verschlüsselt speichern</Button>
      {error && <div className="sm:col-span-3"><Alert>{error}</Alert></div>}
    </form>
  );
}

export function AccessCard({ assetId, admin }: { assetId?: string; admin: boolean }) {
  const queryClient = useQueryClient();
  const refs = useQuery({
    queryKey: ["access", assetId ?? "all"],
    queryFn: () => api.get<AccessEntry[]>("/access-refs", assetId ? { query: { asset_id: assetId } } : undefined),
  });
  const { me } = useAuth();
  const canReveal = me?.can_reveal_secrets === true;
  const [form, setForm] = useState<AccessForm | null>(null);
  const [editing, setEditing] = useState<AccessEntry | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [copying, setCopying] = useState<string | null>(null);
  const [adding, setAdding] = useState<string | null>(null);
  const [category, setCategory] = useState<"" | AccessCategory>("");
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["access"] });
  const shown = (refs.data ?? []).filter((r) => !category || r.category === category);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!form) return;
    setError(null);
    const body = {
      name: form.name.trim(),
      category: form.category,
      username: form.username.trim() || null,
      url: form.url.trim() || null,
      storage_location: form.storage_location.trim() || null,
      notes: form.notes.trim() || null,
      ...(assetId ? {} : { asset_id: form.asset_id || null }),
      // Leer = unverändert; das Passwort wird nie zurückgeliefert
      ...(form.password ? { password: form.password } : {}),
      ...(editing && form.remove_password && !form.password ? { remove_password: true } : {}),
    };
    try {
      if (editing) {
        await api.patch(`/access-refs/${editing.id}`, body, { headers: { "If-Match": `"${editing.version}"` } });
      } else {
        await api.post("/access-refs", { ...body, asset_id: assetId ?? (form.asset_id || null) });
      }
      setForm(null);
      setEditing(null);
      await refresh();
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <Card
      title="Zugänge"
      actions={admin && !form ? <Button variant="secondary" onClick={() => { setEditing(null); setForm(EMPTY_ACCESS); }}>Zugang hinzufügen</Button> : undefined}
    >
      <p className="mb-3 text-sm text-slate-600 dark:text-slate-400">
        Passwörter werden verschlüsselt gespeichert, nie angezeigt und erscheinen in keinem Bericht. Wer das Recht
        „Passwörter abrufen“ hat, kann sie in die Zwischenablage kopieren; jeder Abruf steht im Audit-Log.
      </p>
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      {notice && <div className="mb-3"><Alert kind="success">{notice}</Alert></div>}
      {form && (
        <form onSubmit={submit} aria-label="Zugang" className="mb-4 grid gap-3 sm:grid-cols-2 items-end">
          {!assetId && <AssetPicker value={form.asset_id} onChange={(v) => setForm({ ...form, asset_id: v })} optional />}
          <Field label="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} hint="z. B. Web-Oberfläche" required />
          <Select label="Kategorie" value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value as AccessCategory })}>
            {Object.entries(ACCESS_CATEGORY_LABEL).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </Select>
          <Field label="Benutzername" value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })} autoComplete="off" />
          <Field label="Adresse" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} hint="https://… oder ssh://…" />
          <Field label="Ablageort" value={form.storage_location} onChange={(e) => setForm({ ...form, storage_location: e.target.value })} hint="z. B. Vaultwarden › Homelab › OPNsense" />
          <Field
            label="Passwort"
            type="password"
            autoComplete="new-password"
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            hint={editing?.has_password ? "Hinterlegt – leer lassen, um es zu behalten" : "Optional, wird verschlüsselt gespeichert"}
          />
          <TextArea label="Notizen" value={form.notes} onChange={(e) => setForm({ ...form, notes: e.target.value })} />
          {editing?.has_password && (
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" className="h-4 w-4" checked={form.remove_password} onChange={(e) => setForm({ ...form, remove_password: e.target.checked })} />
              Hinterlegtes Passwort entfernen
            </label>
          )}
          <div className="flex items-end gap-2">
            <Button type="submit" disabled={!form.name.trim()}>Speichern</Button>
            <Button variant="secondary" onClick={() => { setForm(null); setEditing(null); }}>Abbrechen</Button>
          </div>
        </form>
      )}
      {(refs.data?.length ?? 0) > 3 && (
        <div className="mb-3 max-w-xs">
          <Select label="Kategorie anzeigen" value={category} onChange={(e) => setCategory(e.target.value as "" | AccessCategory)}>
            <option value="">Alle</option>
            {Object.entries(ACCESS_CATEGORY_LABEL).map(([value, text]) => <option key={value} value={value}>{text}</option>)}
          </Select>
        </div>
      )}
      {refs.data?.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">Keine Zugänge erfasst.</p>}
      <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
        {shown.map((r) => (
          <li key={r.id} className="flex flex-wrap items-start justify-between gap-2 py-2">
            <dl className="min-w-0 flex-1">
              <p className="flex flex-wrap items-center gap-2 font-medium">
                {r.name}
                {r.category && r.category !== "other" && <Badge tone="info">{ACCESS_CATEGORY_LABEL[r.category]}</Badge>}
              </p>
              {!assetId && (
                <p className="text-xs">
                  {r.asset ? <Link to={`/assets/${r.asset.id}`} className="text-sky-700 underline dark:text-sky-400">{r.asset.name}</Link> : "allgemein"}
                </p>
              )}
              {r.username && <DetailRow label="Benutzer"><span className="font-mono">{r.username}</span></DetailRow>}
              {r.url && <DetailRow label="Adresse"><Url url={r.url} /></DetailRow>}
              {r.storage_location && <DetailRow label="Ablageort">{r.storage_location}</DetailRow>}
              {r.has_password && (
                <DetailRow label="Passwort">
                  <span className="inline-flex flex-wrap items-center gap-2">
                    <span className="font-mono tracking-widest text-slate-500">••••••••</span>
                    {canReveal ? (
                      <CopySecret path={`/access-refs/${r.id}/reveal`} field="password" label={`Passwort von ${r.name}`} buttonText="Passwort kopieren" />
                    ) : (
                      <Badge>verschlüsselt hinterlegt</Badge>
                    )}
                  </span>
                </DetailRow>
              )}
              {(r.extra_secrets ?? []).map((x) => (
                <DetailRow key={x.id} label={x.label}>
                  <span className="inline-flex flex-wrap items-center gap-2">
                    <span className="font-mono tracking-widest text-slate-500">••••••••</span>
                    {canReveal ? (
                      <CopySecret path={`/access-refs/${r.id}/secrets/${x.id}/reveal`} field="value" label={`${x.label} von ${r.name}`} />
                    ) : (
                      <Badge>verschlüsselt hinterlegt</Badge>
                    )}
                    {admin && (
                      <Button variant="ghost" size="sm" onClick={async () => {
                        if (!(await confirmDialog({ title: `${x.label} entfernen?`, message: "Der verschlüsselte Wert wird gelöscht.", confirmLabel: "Entfernen", danger: true }))) return;
                        try { await api.delete(`/access-refs/${r.id}/secrets/${x.id}`); await refresh(); } catch (err) { setError(errorMessage(err)); }
                      }}>Entfernen</Button>
                    )}
                  </span>
                </DetailRow>
              ))}
              {r.notes && <DetailRow label="Notizen"><span className="whitespace-pre-wrap">{r.notes}</span></DetailRow>}
            </dl>
            {admin && (
              <div className="flex flex-wrap gap-1">
                <Button variant="ghost" size="sm" onClick={() => setAdding(adding === r.id ? null : r.id)}>Geheimnis +</Button>
                <Button variant="ghost" size="sm" onClick={() => setCopying(copying === r.id ? null : r.id)}>Kopieren …</Button>
                <Button variant="ghost" size="sm" onClick={() => {
                  setEditing(r);
                  setForm({ asset_id: r.asset?.id ?? "", name: r.name, username: r.username ?? "", url: r.url ?? "", storage_location: r.storage_location ?? "", notes: r.notes ?? "", password: "", remove_password: false, category: r.category ?? "other" });
                }}>Bearbeiten</Button>
                <Button variant="ghost" size="sm" onClick={async () => {
                  if (!(await confirmDialog({ title: `Zugang ${r.name} entfernen?`, message: r.has_password || (r.extra_secrets ?? []).length ? "Hinterlegte Passwörter und Geheimnisse werden ebenfalls gelöscht." : undefined, confirmLabel: "Entfernen", danger: true }))) return;
                  try { await api.delete(`/access-refs/${r.id}`); await refresh(); } catch (err) { setError(errorMessage(err)); }
                }}>Entfernen</Button>
              </div>
            )}
            {adding === r.id && (
              <div className="w-full">
                <AddExtraSecret access={r} onDone={async () => { setAdding(null); await refresh(); }} />
              </div>
            )}
            {copying === r.id && (
              <div className="w-full">
                <CopyAccess
                  access={r}
                  onClose={() => setCopying(null)}
                  onDone={async (text) => {
                    setCopying(null);
                    setNotice(text);
                    await refresh();
                  }}
                />
              </div>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

/** Zugang bei weiteren Assets anlegen (z. B. dasselbe Admin-Konto für alle Container). */
function CopyAccess({ access, onDone, onClose }: { access: AccessEntry; onDone: (text: string) => Promise<void>; onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [type, setType] = useState<AssetType | "">((access.asset?.asset_type as AssetType | undefined) ?? "");
  const search = useDebounced(query.trim());
  const [chosen, setChosen] = useState<Map<string, string>>(new Map());
  const [error, setError] = useState<string | null>(null);
  const results = useQuery({
    queryKey: ["assets", "copy-access", search, type],
    queryFn: () => api.get<AssetPage>("/assets", { query: { q: search, asset_type: type, limit: 200 } }),
  });
  const options = (results.data?.items ?? []).filter((a) => a.id !== access.asset?.id);
  const toggle = (id: string, name: string) =>
    setChosen((prev) => {
      const next = new Map(prev);
      if (next.has(id)) next.delete(id);
      else next.set(id, name);
      return next;
    });
  const allShown = options.length > 0 && options.every((a) => chosen.has(a.id));
  const copy = async () => {
    setError(null);
    try {
      const { created } = await api.post<{ created: number }>(`/access-refs/${access.id}/copy`, { asset_ids: [...chosen.keys()] });
      await onDone(`Zugang „${access.name}“ bei ${created} Asset(s) angelegt${access.has_password ? " (Passwort jeweils verschlüsselt mitkopiert)" : ""}.`);
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  return (
    <div className="mt-2 rounded-lg border border-slate-200 p-3 dark:border-slate-800">
      <p className="mb-2 text-sm font-medium">„{access.name}“ auf weitere Assets kopieren</p>
      {error && <div className="mb-2"><Alert>{error}</Alert></div>}
      <div className="grid gap-2 sm:grid-cols-2 sm:items-end">
        <Field label="Assets suchen" type="search" value={query} onChange={(e) => setQuery(e.target.value)} />
        <Select label="Typ" value={type} onChange={(e) => setType(e.target.value as AssetType | "")}>
          <option value="">Alle Typen</option>
          {Object.entries(ASSET_TYPE_LABEL).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </Select>
      </div>
      <div className="mt-2 flex items-center justify-between text-sm">
        <span className="text-slate-600 dark:text-slate-400">{chosen.size} ausgewählt</span>
        {options.length > 0 && (
          <Button variant="ghost" size="sm" onClick={() => setChosen((prev) => {
            const next = new Map(prev);
            for (const a of options) {
              if (allShown) next.delete(a.id);
              else next.set(a.id, a.name);
            }
            return next;
          })}>
            {allShown ? "Angezeigte abwählen" : `Alle ${options.length} angezeigten wählen`}
          </Button>
        )}
      </div>
      <ul className="mt-1 max-h-56 divide-y divide-slate-200 overflow-y-auto rounded border border-slate-200 text-sm dark:divide-slate-800 dark:border-slate-800">
        {options.map((a) => (
          <li key={a.id}>
            <label className="flex cursor-pointer items-center gap-2 px-2 py-1.5 hover:bg-slate-50 dark:hover:bg-slate-900">
              <input type="checkbox" className="h-4 w-4" checked={chosen.has(a.id)} onChange={() => toggle(a.id, a.name)} />
              <span className="flex-1">{a.name}</span>
              <span className="text-xs text-slate-500">{ASSET_TYPE_LABEL[a.asset_type]}</span>
            </label>
          </li>
        ))}
        {!results.isPending && options.length === 0 && <li className="px-2 py-2 text-slate-600">Keine passenden Assets.</li>}
      </ul>
      <div className="mt-3 flex gap-2">
        <Button disabled={chosen.size === 0} onClick={copy}>Kopieren ({chosen.size})</Button>
        <Button variant="secondary" onClick={onClose}>Abbrechen</Button>
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ Home Assistant

type HaDevice = { name: string; manufacturer: string | null; model: string | null; area: string | null; entities: number };
type HaEntity = { entity_id: string; name: string | null; domain: string; state: string | null };

export function HomeAssistantInfo({ detail }: { detail: AssetDetail }) {
  const f = Object.fromEntries(detail.facts.map((x) => [x.key, x.value])) as Record<string, unknown>;
  const [query, setQuery] = useState("");
  if (f["ha.version"] === undefined) {
    return <Alert kind="info">Noch keine Daten. Lege unter <Link to="/discovery" className="underline">Discovery</Link> eine Home-Assistant-Quelle an.</Alert>;
  }
  const list = <T,>(v: unknown): T[] => (Array.isArray(v) ? (v as T[]) : []);
  const integrations = list<string>(f["ha.integrations"]);
  const devices = list<HaDevice>(f["ha.devices"]);
  const entities = list<HaEntity>(f["ha.entities"]);
  const needle = query.trim().toLowerCase();
  const shown = needle
    ? entities.filter((e) => e.entity_id.includes(needle) || (e.name ?? "").toLowerCase().includes(needle))
    : entities;
  return (
    <>
      <Card title="Home Assistant">
        <dl className="divide-y divide-slate-200 dark:divide-slate-800">
          <DetailRow label="Version">{String(f["ha.version"])}</DetailRow>
          <DetailRow label="Ort">{String(f["ha.location_name"] ?? "–")}</DetailRow>
          <DetailRow label="Entitäten">
            {String(f["ha.entity_count"] ?? 0)}
            {Number(f["ha.unavailable_entities"] ?? 0) > 0 && <span className="ml-2"><Badge tone="warn">{String(f["ha.unavailable_entities"])} nicht verfügbar</Badge></span>}
          </DetailRow>
          <DetailRow label="Geräte">{String(f["ha.device_count"] ?? "–")}</DetailRow>
          <DetailRow label="Bereiche">{list<string>(f["ha.areas"]).join(", ") || "–"}</DetailRow>
          <DetailRow label={`Integrationen (${integrations.length})`}>{integrations.join(", ") || "–"}</DetailRow>
        </dl>
      </Card>
      {devices.length > 0 && (
        <Card title={`Geräte (${devices.length})`}>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead><tr className="text-xs text-slate-600 dark:text-slate-400"><th className="py-1 pr-3">Gerät</th><th className="pr-3">Bereich</th><th className="pr-3">Hersteller / Modell</th><th>Entitäten</th></tr></thead>
              <tbody className="divide-y divide-slate-200 dark:divide-slate-800">
                {devices.map((d, i) => (
                  <tr key={`${d.name}-${i}`}><td className="py-1 pr-3">{d.name}</td><td className="pr-3">{d.area ?? "–"}</td><td className="pr-3">{[d.manufacturer, d.model].filter(Boolean).join(" ") || "–"}</td><td>{d.entities}</td></tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}
      <Card title={`Entitäten (${entities.length})`}>
        <Field label="Suchen" value={query} onChange={(e) => setQuery(e.target.value)} />
        <ul className="mt-3 max-h-96 divide-y divide-slate-200 overflow-y-auto text-sm dark:divide-slate-800">
          {shown.slice(0, 500).map((e) => (
            <li key={e.entity_id} className="flex justify-between gap-2 py-1">
              <span className="min-w-0"><span className="font-mono text-xs">{e.entity_id}</span>{e.name && <span className="ml-2">{e.name}</span>}</span>
              <span className={e.state === "unavailable" ? "text-amber-700 dark:text-amber-300" : "text-slate-600 dark:text-slate-400"}>{e.state}</span>
            </li>
          ))}
        </ul>
        {shown.length > 500 && <p className="mt-2 text-xs text-slate-600 dark:text-slate-400">Die ersten 500 von {shown.length} Treffern; Suche eingrenzen.</p>}
      </Card>
    </>
  );
}

export function ServicesPage() {
  return <AdminAware render={(admin) => (<><h1 className="text-2xl font-semibold tracking-tight">Dienste</h1><ServicesCard admin={admin} /></>)} />;
}

export function AccessPage() {
  return <AdminAware render={(admin) => (<><h1 className="text-2xl font-semibold tracking-tight">Zugänge</h1><AccessCard admin={admin} /></>)} />;
}

function AdminAware({ render }: { render: (admin: boolean) => ReactNode }) {
  const { me } = useAuth();
  return <>{render(me?.role === "admin")}</>;
}
