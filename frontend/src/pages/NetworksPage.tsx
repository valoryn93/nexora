import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { api, errorMessage } from "../api/client";
import { ASSET_TYPE_LABEL, formatValue, type Network, type NetworkDetail } from "../api/inventory";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, DetailRow, Field } from "../components/ui";
import { confirmDialog } from "../components/confirm";

type NetworkForm = { name: string; vlan_id: string; cidr: string; gateway: string; dns: string; purpose: string };
const EMPTY: NetworkForm = { name: "", vlan_id: "", cidr: "", gateway: "", dns: "", purpose: "" };

function toPayload(f: NetworkForm) {
  return {
    name: f.name.trim(),
    vlan_id: f.vlan_id ? Number(f.vlan_id) : null,
    cidr: f.cidr.trim(),
    gateway: f.gateway.trim() || null,
    dns_servers: f.dns.split(/[\s,;]+/).map((d) => d.trim()).filter(Boolean),
    purpose: f.purpose.trim() || null,
  };
}

function NetworkFields({ form, setForm }: { form: NetworkForm; setForm: (f: NetworkForm) => void }) {
  return (
    <>
      <Field label="Name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
      <Field label="Netz (CIDR)" required placeholder="192.168.10.0/24" value={form.cidr} onChange={(e) => setForm({ ...form, cidr: e.target.value })} />
      <Field label="VLAN-ID" inputMode="numeric" value={form.vlan_id} onChange={(e) => setForm({ ...form, vlan_id: e.target.value })} />
      <Field label="Gateway" placeholder="192.168.10.1" value={form.gateway} onChange={(e) => setForm({ ...form, gateway: e.target.value })} />
      <Field label="DNS-Server" hint="Mehrere durch Komma getrennt" value={form.dns} onChange={(e) => setForm({ ...form, dns: e.target.value })} />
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
      <ul className="divide-y divide-slate-200 rounded-xl border border-slate-200 dark:divide-slate-800 dark:border-slate-800">
        {networks.data?.map((n) => (
          <li key={n.id}>
            <Link to={`/netze/${n.id}`} className="flex flex-wrap items-center justify-between gap-2 px-4 py-3 hover:bg-slate-50 dark:hover:bg-slate-900">
              <div>
                <p className="font-medium">
                  {n.name} <code className="font-mono text-sm font-normal">{n.cidr}</code>
                </p>
                <p className="text-sm text-slate-600 dark:text-slate-400">{n.purpose ?? usage(n)}</p>
              </div>
              {n.vlan_id !== null && <Badge tone="info">VLAN {n.vlan_id}</Badge>}
            </Link>
          </li>
        ))}
        {networks.data?.length === 0 && <li className="px-4 py-6 text-sm text-slate-600">Noch keine Netze erfasst.</li>}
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
              <Button variant="secondary" onClick={() => setEditing({ name: n.name, vlan_id: n.vlan_id?.toString() ?? "", cidr: n.cidr, gateway: n.gateway ?? "", dns: n.dns_servers.join(", "), purpose: n.purpose ?? "" })}>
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
            <DetailRow label="VLAN">{formatValue(n.vlan_id)}</DetailRow>
            <DetailRow label="Gateway">{formatValue(n.gateway)}</DetailRow>
            <DetailRow label="DNS-Server">{formatValue(n.dns_servers)}</DetailRow>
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
