import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { api, errorMessage } from "../api/client";
import {
  ASSET_TYPE_LABEL,
  NETWORK_KIND_LABEL,
  formatValue,
  type Network,
  type NetworkDetail,
  type NetworkKind,
} from "../api/inventory";
import { useSites } from "../api/knowledge";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, DetailRow, Field, Select } from "../components/ui";
import { confirmDialog } from "../components/confirm";
import NetworkBulkBar from "../components/NetworkBulkBar";

type NetworkForm = {
  name: string;
  vlan_id: string;
  cidr: string;
  gateway: string;
  dns: string;
  purpose: string;
  site_id: string;
  kind: "" | NetworkKind;
  dns_suffix: string;
  dhcp_range: string;
  ipv6_prefix: string;
};
const EMPTY: NetworkForm = {
  name: "", vlan_id: "", cidr: "", gateway: "", dns: "", purpose: "",
  site_id: "", kind: "", dns_suffix: "", dhcp_range: "", ipv6_prefix: "",
};

function fromNetwork(n: Network): NetworkForm {
  return {
    name: n.name, vlan_id: n.vlan_id?.toString() ?? "", cidr: n.cidr, gateway: n.gateway ?? "",
    dns: n.dns_servers.join(", "), purpose: n.purpose ?? "", site_id: n.site_id ?? "", kind: n.kind ?? "",
    dns_suffix: n.dns_suffix ?? "", dhcp_range: n.dhcp_range ?? "", ipv6_prefix: n.ipv6_prefix ?? "",
  };
}

function toPayload(f: NetworkForm) {
  return {
    name: f.name.trim(),
    vlan_id: f.vlan_id ? Number(f.vlan_id) : null,
    cidr: f.cidr.trim(),
    gateway: f.gateway.trim() || null,
    dns_servers: f.dns.split(/[\s,;]+/).map((d) => d.trim()).filter(Boolean),
    purpose: f.purpose.trim() || null,
    site_id: f.site_id || null,
    kind: f.kind || null,
    dns_suffix: f.dns_suffix.trim() || null,
    dhcp_range: f.dhcp_range.trim() || null,
    ipv6_prefix: f.ipv6_prefix.trim() || null,
  };
}

function NetworkFields({ form, setForm }: { form: NetworkForm; setForm: (f: NetworkForm) => void }) {
  const sites = useSites();
  return (
    <>
      <Field label="Name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      <Field label="Netz (CIDR)" required placeholder="192.168.10.0/24" value={form.cidr} onChange={(e) => setForm({ ...form, cidr: e.target.value })} />
      <Field label="VLAN-ID" inputMode="numeric" value={form.vlan_id} onChange={(e) => setForm({ ...form, vlan_id: e.target.value })} />
      <Field label="Gateway" placeholder="192.168.10.1" value={form.gateway} onChange={(e) => setForm({ ...form, gateway: e.target.value })} />
      <Field label="DNS-Server" hint="Mehrere durch Komma getrennt (1., 2. …)" value={form.dns} onChange={(e) => setForm({ ...form, dns: e.target.value })} />
      <Field label="DNS-Suffix" placeholder="home.lan" value={form.dns_suffix} onChange={(e) => setForm({ ...form, dns_suffix: e.target.value })} />
      <Field label="DHCP-Bereich" hint="z. B. 192.168.20.10-199" value={form.dhcp_range} onChange={(e) => setForm({ ...form, dhcp_range: e.target.value })} />
      <Field label="IPv6-Präfix" placeholder="fd00:10::/64" value={form.ipv6_prefix} onChange={(e) => setForm({ ...form, ipv6_prefix: e.target.value })} />
      <Select label="Netzart" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value as "" | NetworkKind })}>
        <option value="">– keine –</option>
        {Object.entries(NETWORK_KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
      </Select>
      <Select label="Standort" value={form.site_id} onChange={(e) => setForm({ ...form, site_id: e.target.value })}>
        <option value="">– keiner –</option>
        {sites.data?.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
      </Select>
      <Field label="Zweck" value={form.purpose} onChange={(e) => setForm({ ...form, purpose: e.target.value })} />
    </>
  );
}

function usage(n: Network) {
  const pct = n.capacity > 0 ? Math.round((n.address_count / n.capacity) * 100) : 0;
  return `${n.address_count} von ${n.capacity} Adressen (${pct} %)`;
}

export function NetworksPage() {
  const { me } = useAuth();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<NetworkForm>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const networks = useQuery({ queryKey: ["networks"], queryFn: () => api.get<Network[]>("/networks") });
  const sites = useSites();
  const [params, setParams] = useSearchParams();
  const site = params.get("standort") ?? "";
  const shown = (networks.data ?? []).filter((n) => !site || n.site_id === site);
  const siteName = (id: string | null) => sites.data?.find((x) => x.id === id)?.name;
  const isAdmin = me?.role === "admin";

  // Auswahl für die Sammeländerung; ein anderer Standortfilter beginnt mit leerer Auswahl.
  const [selected, setSelected] = useState<Set<string>>(new Set());
  useEffect(() => setSelected(new Set()), [site]);
  const shownIds = shown.map((n) => n.id);
  const allSelected = shownIds.length > 0 && shownIds.every((id) => selected.has(id));
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const toggleAll = () => setSelected(allSelected ? new Set() : new Set(shownIds));

  const create = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    try {
      await api.post("/networks", toPayload(form));
      setForm(EMPTY);
      await queryClient.invalidateQueries({ queryKey: ["networks"] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Netze</h1>
      {networks.error && <Alert>{errorMessage(networks.error)}</Alert>}
      {(sites.data?.length ?? 0) > 0 && (
        <div className="max-w-xs">
          <Select label="Standort" value={site} onChange={(e) => setParams(e.target.value ? { standort: e.target.value } : {}, { replace: true })}>
            <option value="">Alle</option>
            {sites.data?.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}
          </Select>
        </div>
      )}
      {isAdmin && <NetworkBulkBar ids={[...selected]} onClear={() => setSelected(new Set())} />}
      {isAdmin && shown.length > 0 && (
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={allSelected} onChange={toggleAll} />
          Alle angezeigten Netze auswählen
        </label>
      )}
      <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
        {shown.map((n) => (
          <li key={n.id} className="flex items-center">
            {isAdmin && (
              <input
                type="checkbox"
                className="ml-4 shrink-0"
                aria-label={`${n.name} auswählen`}
                checked={selected.has(n.id)}
                onChange={() => toggle(n.id)}
              />
            )}
            <Link to={`/netze/${n.id}`} className="flex min-w-0 flex-1 flex-wrap items-center justify-between gap-2 px-4 py-3 hover:bg-slate-50 dark:hover:bg-slate-900">
              <div>
                <p className="font-medium">
                  {n.name} <code className="font-mono text-sm font-normal">{n.cidr}</code>
                </p>
                <p className="text-sm text-slate-600 dark:text-slate-400">
                  {[n.purpose ?? usage(n), siteName(n.site_id)].filter(Boolean).join(" · ")}
                </p>
              </div>
              <span className="flex flex-wrap gap-1">
                {n.kind && <Badge>{NETWORK_KIND_LABEL[n.kind]}</Badge>}
                {n.vlan_id !== null && <Badge tone="info">VLAN {n.vlan_id}</Badge>}
              </span>
            </Link>
          </li>
        ))}
        {networks.data && shown.length === 0 && <li className="px-4 py-6 text-sm text-slate-600">Noch keine Netze erfasst.</li>}
      </ul>
      {me?.role === "admin" && (
        <Card title="Neues Netz">
          <form onSubmit={create} className="grid gap-3 sm:grid-cols-3 sm:items-end" aria-label="Netz anlegen">
            <NetworkFields form={form} setForm={setForm} />
            <Button type="submit">Anlegen</Button>
            {error && <div className="sm:col-span-3"><Alert>{error}</Alert></div>}
          </form>
        </Card>
      )}
    </>
  );
}

export function NetworkDetailPage() {
  const { id = "" } = useParams();
  const { me } = useAuth();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState<NetworkForm | null>(null);
  const [error, setError] = useState<string | null>(null);
  const detail = useQuery({ queryKey: ["network", id], queryFn: () => api.get<NetworkDetail>(`/networks/${id}`) });
  const sites = useSites();

  if (detail.isPending) return <p className="text-sm">Wird geladen …</p>;
  if (detail.error) return <Alert>{errorMessage(detail.error)}</Alert>;
  const n = detail.data.network;

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!editing) return;
    setError(null);
    try {
      await api.patch(`/networks/${n.id}`, toPayload(editing), { headers: { "If-Match": `"${n.version}"` } });
      setEditing(null);
      await queryClient.invalidateQueries({ queryKey: ["network", id] });
      await queryClient.invalidateQueries({ queryKey: ["networks"] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const remove = async () => {
    if (!(await confirmDialog({ title: `Netz ${n.name} löschen?`, message: "Zugeordnete Adressen bleiben erhalten.", confirmLabel: "Löschen", danger: true }))) return;
    try {
      await api.delete(`/networks/${n.id}`);
      await queryClient.invalidateQueries({ queryKey: ["networks"] });
      navigate("/netze", { replace: true });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <>
      <div>
        <p className="text-sm"><Link to="/netze" className="text-sky-700 underline dark:text-sky-400">Netze</Link></p>
        <h1 className="text-2xl font-semibold tracking-tight">{n.name}</h1>
      </div>
      {error && <Alert>{error}</Alert>}
      <Card
        title="Netz"
        actions={
          me?.role === "admin" && !editing ? (
            <div className="flex gap-2">
              <Button variant="secondary" onClick={() => setEditing(fromNetwork(n))}>
                Bearbeiten
              </Button>
              <Button variant="danger" onClick={remove}>Löschen</Button>
            </div>
          ) : undefined
        }
      >
        {editing ? (
          <form onSubmit={save} className="grid gap-3 sm:grid-cols-3 sm:items-end" aria-label="Netz bearbeiten">
            <NetworkFields form={editing} setForm={setEditing} />
            <div className="flex gap-2">
              <Button type="submit">Speichern</Button>
              <Button variant="secondary" onClick={() => setEditing(null)}>Abbrechen</Button>
            </div>
          </form>
        ) : (
          <dl className="divide-y divide-slate-200 dark:divide-slate-800">
            <DetailRow label="Netz">{n.cidr}</DetailRow>
            {n.ipv6_prefix && <DetailRow label="IPv6-Präfix">{n.ipv6_prefix}</DetailRow>}
            <DetailRow label="Netzart">{n.kind ? NETWORK_KIND_LABEL[n.kind] : "–"}</DetailRow>
            <DetailRow label="Standort">{formatValue(sites.data?.find((x) => x.id === n.site_id)?.name ?? null)}</DetailRow>
            <DetailRow label="VLAN">{formatValue(n.vlan_id)}</DetailRow>
            <DetailRow label="Gateway">{formatValue(n.gateway)}</DetailRow>
            <DetailRow label="DNS-Server 1">{formatValue(n.dns_servers[0] ?? null)}</DetailRow>
            <DetailRow label="DNS-Server 2">{formatValue(n.dns_servers[1] ?? null)}</DetailRow>
            {n.dns_servers.length > 2 && <DetailRow label="Weitere DNS-Server">{n.dns_servers.slice(2).join(", ")}</DetailRow>}
            <DetailRow label="DNS-Suffix">{formatValue(n.dns_suffix)}</DetailRow>
            <DetailRow label="DHCP-Bereich">{formatValue(n.dhcp_range)}</DetailRow>
            <DetailRow label="Zweck">{formatValue(n.purpose)}</DetailRow>
            <DetailRow label="Belegung">{usage(n)}</DetailRow>
          </dl>
        )}
      </Card>
      <Card title="Adressen in diesem Netz">
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {detail.data.addresses.map((a) => (
            <li key={`${a.address}-${a.asset.id}-${a.interface}`} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
              <code className="font-mono">{a.address}</code>
              <span>
                <Link to={`/assets/${a.asset.id}`} className="text-sky-700 underline dark:text-sky-400">{a.asset.name}</Link>{" "}
                <span className="text-slate-600 dark:text-slate-400">({ASSET_TYPE_LABEL[a.asset.asset_type]}, {a.interface})</span>
              </span>
            </li>
          ))}
          {detail.data.addresses.length === 0 && <li className="py-2 text-sm text-slate-600">Keine Adressen zugeordnet.</li>}
        </ul>
      </Card>
    </>
  );
}
