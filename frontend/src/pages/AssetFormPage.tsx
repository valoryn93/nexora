import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router";
import { api, errorMessage } from "../api/client";
import {
  ASSET_STATUS_LABEL,
  ASSET_TYPE_LABEL,
  type Asset,
  type AssetDetail,
  type AssetPage,
  type AssetStatus,
  type AssetType,
} from "../api/inventory";
import { useSites } from "../api/knowledge";
import { Alert, Button, Card, Field, Select, TextArea } from "../components/ui";

// Geräte, auf denen nichts laufen kann – nur als „Verbunden mit“ wählbar (wie im Backend)
const NOT_A_HOST = new Set<AssetType>(["router", "firewall", "switch", "access_point", "printer", "iot", "client", "ups"]);

type FormState = {
  name: string;
  asset_type: AssetType;
  status: AssetStatus;
  parent_id: string;
  connected_to_id: string;
  hostname: string;
  role: string;
  site_id: string;
  location: string;
  manufacturer: string;
  model: string;
  serial_number: string;
  tags: string;
  description: string;
};

const EMPTY: FormState = {
  name: "", asset_type: "lxc", status: "active", parent_id: "", connected_to_id: "", hostname: "", role: "", site_id: "", location: "",
  manufacturer: "", model: "", serial_number: "", tags: "", description: "",
};

function fromAsset(a: Asset): FormState {
  return {
    name: a.name, asset_type: a.asset_type, status: a.status, parent_id: a.parent_id ?? "",
    connected_to_id: a.connected_to_id ?? "", hostname: a.hostname ?? "", role: a.role ?? "",
    site_id: a.site_id ?? "", location: a.location ?? "", manufacturer: a.manufacturer ?? "",
    model: a.model ?? "", serial_number: a.serial_number ?? "", tags: a.tags.join(", "),
    description: a.description ?? "",
  };
}

function toPayload(f: FormState) {
  const text = (v: string) => (v.trim() ? v.trim() : null);
  return {
    name: f.name.trim(),
    asset_type: f.asset_type,
    status: f.status,
    parent_id: f.parent_id || null,
    connected_to_id: f.connected_to_id || null,
    hostname: text(f.hostname),
    role: text(f.role),
    site_id: f.site_id || null,
    location: text(f.location),
    manufacturer: text(f.manufacturer),
    model: text(f.model),
    serial_number: text(f.serial_number),
    description: text(f.description),
    tags: f.tags.split(",").map((t) => t.trim()).filter(Boolean),
  };
}

function AssetForm({ initial, existing }: { initial: FormState; existing: Asset | null }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<FormState>(initial);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  // Mögliche übergeordnete Assets (Hosts); bei Bearbeitung ohne das Asset selbst.
  const parents = useQuery({
    queryKey: ["assets", "parents"],
    queryFn: () => api.get<AssetPage>("/assets", { query: { limit: 500 } }),
  });

  const sites = useSites();
  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((prev) => ({ ...prev, [key]: value }));

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const payload = toPayload(form);
      const result = existing
        ? await api.patch<AssetDetail>(`/assets/${existing.id}`, payload, {
            headers: { "If-Match": `"${existing.version}"` },
          })
        : await api.post<AssetDetail>("/assets", payload);
      await queryClient.invalidateQueries({ queryKey: ["assets"] });
      await queryClient.invalidateQueries({ queryKey: ["asset", result.asset.id] });
      navigate(`/assets/${result.asset.id}`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="flex flex-col gap-4" aria-label="Asset bearbeiten">
      {error && <Alert>{error}</Alert>}
      <div className="grid gap-4 sm:grid-cols-2 items-end">
        <Field label="Name" required maxLength={100} value={form.name} onChange={(e) => set("name", e.target.value)} />
        <Select label="Typ" value={form.asset_type} onChange={(e) => set("asset_type", e.target.value as AssetType)}>
          {Object.entries(ASSET_TYPE_LABEL).map(([v, l]) => (
            <option key={v} value={v}>{l}</option>
          ))}
        </Select>
        <Select label="Status" value={form.status} onChange={(e) => set("status", e.target.value as AssetStatus)}>
          {Object.entries(ASSET_STATUS_LABEL).map(([v, l]) => (
            <option key={v} value={v}>{l}</option>
          ))}
        </Select>
        <Field label="Hostname" autoCapitalize="none" value={form.hostname} onChange={(e) => set("hostname", e.target.value)} hint="z. B. dns01.home.lan" />
        <Field label="Funktion" maxLength={200} value={form.role} onChange={(e) => set("role", e.target.value)} hint="Wofür das Gerät da ist, z. B. PiHole Gastnetz" />
        <Select
          label="Läuft auf"
          hint="Host, auf dem das System läuft – z. B. der Proxmox-Knoten"
          value={form.parent_id}
          onChange={(e) => set("parent_id", e.target.value)}
        >
          <option value="">– keinem –</option>
          {parents.data?.items
            .filter((a) => a.id !== existing?.id && (!NOT_A_HOST.has(a.asset_type) || a.id === form.parent_id))
            .map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} ({ASSET_TYPE_LABEL[a.asset_type]})
              </option>
            ))}
        </Select>
        <Select
          label="Verbunden mit"
          hint="Gerät, hinter dem es im Netz hängt – z. B. Firewall oder Switch"
          value={form.connected_to_id}
          onChange={(e) => set("connected_to_id", e.target.value)}
        >
          <option value="">– keinem –</option>
          {parents.data?.items
            .filter((a) => a.id !== existing?.id)
            .map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} ({ASSET_TYPE_LABEL[a.asset_type]})
              </option>
            ))}
        </Select>
        <Select label="Standort" value={form.site_id} onChange={(e) => set("site_id", e.target.value)} hint="Standorte legst Du unter Inventar › Standorte an">
          <option value="">– keiner –</option>
          {sites.data?.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
        </Select>
        <Field label="Ort" value={form.location} onChange={(e) => set("location", e.target.value)} hint="Innerhalb des Standorts, z. B. Keller, Rack" />
        <Field label="Hersteller" value={form.manufacturer} onChange={(e) => set("manufacturer", e.target.value)} />
        <Field label="Modell" value={form.model} onChange={(e) => set("model", e.target.value)} />
        <Field label="Seriennummer" value={form.serial_number} onChange={(e) => set("serial_number", e.target.value)} />
        <Field label="Tags" value={form.tags} onChange={(e) => set("tags", e.target.value)} hint="Durch Komma getrennt, z. B. dns, kritisch" />
      </div>
      <TextArea label="Beschreibung" value={form.description} onChange={(e) => set("description", e.target.value)} />
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={busy}>
          {existing ? "Speichern" : "Anlegen"}
        </Button>
        <Button variant="secondary" onClick={() => navigate(existing ? `/assets/${existing.id}` : "/assets")}>
          Abbrechen
        </Button>
      </div>
    </form>
  );
}

export default function AssetFormPage() {
  const { id } = useParams();
  const detail = useQuery({
    queryKey: ["asset", id],
    queryFn: () => api.get<AssetDetail>(`/assets/${id}`),
    enabled: Boolean(id),
  });

  if (id && detail.isPending) return <p className="text-sm">Wird geladen …</p>;
  if (id && detail.error) return <Alert>{errorMessage(detail.error)}</Alert>;
  const existing = detail.data?.asset ?? null;
  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">
        {existing ? `${existing.name} bearbeiten` : "Neues Asset"}
      </h1>
      <Card title="Stammdaten">
        <AssetForm key={existing?.version ?? "neu"} initial={existing ? fromAsset(existing) : EMPTY} existing={existing} />
      </Card>
    </>
  );
}
