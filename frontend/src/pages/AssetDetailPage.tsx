import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router";
import { api, errorMessage } from "../api/client";
import {
  ASSET_STATUS_LABEL,
  ASSET_TYPE_LABEL,
  FIELD_LABEL,
  formatValue,
  type AssetDetail,
  type AssetRef,
  type ChangeEvent,
  type Interface,
} from "../api/inventory";
import { formatBytes, isBackup } from "../api/discovery";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, DetailRow, Field, formatDateTime } from "../components/ui";
import { AccessCard, DocTab, HomeAssistantInfo, ServicesCard } from "./AssetDocs";
import { LinkedRecords } from "./KnowledgePages";
import { useSites } from "../api/knowledge";
import { LinksCard, NetworkCard, SnmpCard, SshCard, SystemTab } from "./AssetSystem";
import { statusTone } from "./AssetsPage";
import { previewUrl, useStartReport } from "./ReportsPage";
import StatusDot, { healthOf } from "../components/StatusDot";
import { confirmDialog } from "../components/confirm";

const SSH_TYPES = ["pve_node", "pbs", "lxc", "vm", "server", "nas", "other"];

type Tab = "overview" | "doc" | "services" | "system" | "history";
const TABS: [Tab, string][] = [
  ["overview", "Übersicht"],
  ["doc", "Dokumentation"],
  ["services", "Dienste & Zugänge"],
  ["system", "Systemdaten"],
  ["history", "Historie"],
];

function useRun() {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };
  return { error, busy, run };
}

function BackupCard({ detail }: { detail: AssetDetail }) {
  const fact = detail.facts.find((f) => f.key === "backup");
  if (!fact || !isBackup(fact.value)) return null;
  const b = fact.value;
  const tone = b.count === 0 ? "bad" : b.verify === "failed" ? "bad" : b.verify === "ok" ? "good" : "warn";
  const verifyLabel = { ok: "erfolgreich", failed: "fehlgeschlagen", none: "nicht geprüft" }[b.verify];
  return (
    <Card title="Sicherung (PBS)" actions={<Badge tone={tone}>{b.count === 0 ? "Keine Sicherung" : `Prüfung ${verifyLabel}`}</Badge>}>
      <dl className="divide-y divide-slate-200 dark:divide-slate-800">
        <DetailRow label="Letzte Sicherung">{formatDateTime(b.last_at)}</DetailRow>
        <DetailRow label="Anzahl Sicherungen">{b.count}</DetailRow>
        <DetailRow label="Größe (letzte)">{formatBytes(b.size_bytes)}</DetailRow>
        <DetailRow label="Ablage">{b.locations.join(", ") || "–"}</DetailRow>
        {b.protected && <DetailRow label="Geschützt">ja</DetailRow>}
        <DetailRow label="Stand">{formatDateTime(b.checked_at)}</DetailRow>
      </dl>
    </Card>
  );
}

function RefList({ title, items }: { title: string; items: AssetRef[] }) {
  if (items.length === 0) return null;
  return (
    <div className="mt-4">
      <h3 className="mb-2 text-sm font-medium">{title} ({items.length})</h3>
      <ul className="flex flex-wrap gap-2">
        {items.map((c) => (
          <li key={c.id}>
            <Link to={`/assets/${c.id}`} className="rounded-lg border border-slate-300 px-2 py-1 text-sm hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
              {c.name}
            </Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Overview({ detail }: { detail: AssetDetail }) {
  const a = detail.asset;
  const sites = useSites();
  const site = sites.data?.find((s) => s.id === a.site_id);
  return (
    <>
    <Card title="Übersicht">
      <dl className="divide-y divide-slate-200 dark:divide-slate-800">
        <DetailRow label="Typ">{ASSET_TYPE_LABEL[a.asset_type]}</DetailRow>
        {a.role && <DetailRow label="Funktion">{a.role}</DetailRow>}
        <DetailRow label="Status">
          <Badge tone={statusTone(a.status)}>{ASSET_STATUS_LABEL[a.status]}</Badge>
        </DetailRow>
        <DetailRow label="Läuft auf">
          {detail.parent ? <Link className="text-sky-700 underline dark:text-sky-400" to={`/assets/${detail.parent.id}`}>{detail.parent.name}</Link> : "–"}
        </DetailRow>
        <DetailRow label="Verbunden mit">
          {detail.connected_to ? <Link className="text-sky-700 underline dark:text-sky-400" to={`/assets/${detail.connected_to.id}`}>{detail.connected_to.name}</Link> : "–"}
        </DetailRow>
        <DetailRow label="Hostname">{formatValue(a.hostname)}</DetailRow>
        <DetailRow label="Standort">{formatValue([site?.name, a.location].filter(Boolean))}</DetailRow>
        <DetailRow label="Hersteller / Modell">{formatValue([a.manufacturer, a.model].filter(Boolean))}</DetailRow>
        <DetailRow label="Seriennummer">{formatValue(a.serial_number)}</DetailRow>
        <DetailRow label="Tags">{formatValue(a.tags)}</DetailRow>
        <DetailRow label="Beschreibung">
          <span className="whitespace-pre-wrap">{formatValue(a.description)}</span>
        </DetailRow>
        <DetailRow label="Herkunft">{a.source === "manual" ? "Manuell erfasst" : "Discovery"}</DetailRow>
        <DetailRow label="Geändert">{formatDateTime(a.updated_at)}</DetailRow>
      </dl>
      <RefList title="Läuft hier" items={detail.children} />
      <RefList title="Hier angebunden" items={detail.connected ?? []} />
    </Card>
    <NetworkCard detail={detail} />
    <BackupCard detail={detail} />
    </>
  );
}

function InterfaceBlock({ detail, iface, admin, refresh }: { detail: AssetDetail; iface: Interface; admin: boolean; refresh: () => Promise<void> }) {
  const [address, setAddress] = useState("");
  const { error, busy, run } = useRun();
  const addresses = detail.addresses.filter((a) => a.interface_id === iface.id);

  const add = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await api.post(`/interfaces/${iface.id}/addresses`, { address, is_primary: detail.addresses.length === 0 });
      setAddress("");
      await refresh();
    });
  };

  return (
    <li className="py-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-medium">
          {iface.name}{" "}
          <span className="text-sm font-normal text-slate-600 dark:text-slate-400">
            {[iface.mac, iface.bridge && `Bridge ${iface.bridge}`, iface.mtu && `MTU ${iface.mtu}`, iface.vlan_ids.length > 0 && `VLAN ${iface.vlan_ids.join(", ")}`]
              .filter(Boolean)
              .join(" · ")}
          </span>
        </p>
        {admin && (
          <Button
            variant="ghost"
            onClick={async () => {
              if (!(await confirmDialog({ title: `Schnittstelle ${iface.name} löschen?`, message: "Alle Adressen der Schnittstelle werden mitgelöscht.", confirmLabel: "Löschen", danger: true }))) return;
              void run(async () => {
                await api.delete(`/interfaces/${iface.id}`);
                await refresh();
              });
            }}
          >
            Löschen
          </Button>
        )}
      </div>
      <ul className="mt-1 flex flex-col gap-1">
        {addresses.map((a) => (
          <li key={a.id} className="flex flex-wrap items-center gap-2 text-sm">
            <code className="font-mono">{a.address}</code>
            {a.is_primary && <Badge tone="info">primär</Badge>}
            {a.conflicts.length > 0 && <Badge tone="warn">auch bei {a.conflicts.join(", ")}</Badge>}
            {admin && !a.is_primary && (
              <Button variant="ghost" size="sm" onClick={() => run(async () => { await api.post(`/addresses/${a.id}/primary`); await refresh(); })}>
                Als primär
              </Button>
            )}
            {admin && (
              <Button variant="ghost" size="sm" aria-label={`Adresse ${a.address} entfernen`} onClick={() => run(async () => { await api.delete(`/addresses/${a.id}`); await refresh(); })}>
                Entfernen
              </Button>
            )}
          </li>
        ))}
      </ul>
      {error && <div className="mt-2"><Alert>{error}</Alert></div>}
      {admin && (
        <form onSubmit={add} className="mt-2 flex flex-wrap items-end gap-2" aria-label={`Adresse für ${iface.name} hinzufügen`}>
          <Field label={`IP-Adresse für ${iface.name}`} hint="Mit Präfixlänge" value={address} onChange={(e) => setAddress(e.target.value)} required />
          <Button type="submit" variant="secondary" disabled={busy}>Hinzufügen</Button>
        </form>
      )}
    </li>
  );
}

function NetworkTab({ detail, admin, refresh }: { detail: AssetDetail; admin: boolean; refresh: () => Promise<void> }) {
  const [form, setForm] = useState({ name: "", mac: "", mtu: "", vlan_ids: "", bridge: "" });
  const { error, busy, run } = useRun();

  const create = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await api.post(`/assets/${detail.asset.id}/interfaces`, {
        name: form.name,
        mac: form.mac || null,
        mtu: form.mtu ? Number(form.mtu) : null,
        vlan_ids: form.vlan_ids.split(",").map((v) => v.trim()).filter(Boolean).map(Number),
        bridge: form.bridge || null,
      });
      setForm({ name: "", mac: "", mtu: "", vlan_ids: "", bridge: "" });
      await refresh();
    });
  };

  return (
    <Card title="Schnittstellen und IP-Adressen">
      <ul className="divide-y divide-slate-200 dark:divide-slate-800">
        {detail.interfaces.map((i) => (
          <InterfaceBlock key={i.id} detail={detail} iface={i} admin={admin} refresh={refresh} />
        ))}
        {detail.interfaces.length === 0 && <li className="py-3 text-sm text-slate-600">Keine Schnittstellen erfasst.</li>}
      </ul>
      {admin && (
        <form onSubmit={create} className="mt-6 grid gap-3 border-t border-slate-200 pt-4 sm:grid-cols-3 dark:border-slate-800 items-end" aria-label="Schnittstelle anlegen">
          <Field label="Name" required value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
          <Field label="MAC" value={form.mac} onChange={(e) => setForm({ ...form, mac: e.target.value })} />
          <Field label="Bridge" value={form.bridge} onChange={(e) => setForm({ ...form, bridge: e.target.value })} />
          <Field label="MTU" inputMode="numeric" value={form.mtu} onChange={(e) => setForm({ ...form, mtu: e.target.value })} />
          <Field label="VLANs" hint="Mehrere durch Komma getrennt" value={form.vlan_ids} onChange={(e) => setForm({ ...form, vlan_ids: e.target.value })} />
          <div className="flex items-end">
            <Button type="submit" disabled={busy}>Schnittstelle anlegen</Button>
          </div>
          {error && <div className="sm:col-span-3"><Alert>{error}</Alert></div>}
        </form>
      )}
    </Card>
  );
}

function parseFactValue(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}

function FactsTab({ detail, admin, refresh }: { detail: AssetDetail; admin: boolean; refresh: () => Promise<void> }) {
  const [key, setKey] = useState("");
  const [value, setValue] = useState("");
  const { error, busy, run } = useRun();

  const save = (e: FormEvent) => {
    e.preventDefault();
    void run(async () => {
      await api.put(`/assets/${detail.asset.id}/facts/${encodeURIComponent(key)}`, { value: parseFactValue(value) });
      setKey("");
      setValue("");
      await refresh();
    });
  };

  return (
    <Card title="Eigenschaften">
      <dl className="divide-y divide-slate-200 dark:divide-slate-800">
        {detail.facts.map((f) => (
          <div key={f.key} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <dt className="font-mono text-sm">{f.key}</dt>
            <dd className="flex items-center gap-2 text-sm">
              <span className="break-all">{formatValue(f.value)}</span>
              <Badge>{f.source === "manual" ? "manuell" : "Discovery"}</Badge>
              {admin && (
                <Button variant="ghost" size="sm" aria-label={`Eigenschaft ${f.key} löschen`} onClick={() => run(async () => { await api.delete(`/assets/${detail.asset.id}/facts/${encodeURIComponent(f.key)}`); await refresh(); })}>
                  Löschen
                </Button>
              )}
            </dd>
          </div>
        ))}
        {detail.facts.length === 0 && <p className="py-2 text-sm text-slate-600">Keine Eigenschaften erfasst.</p>}
      </dl>
      {admin && (
        <form onSubmit={save} className="mt-4 grid gap-3 sm:grid-cols-3 sm:items-end" aria-label="Eigenschaft setzen">
          <Field label="Schlüssel" pattern="[a-z][a-z0-9_.]{0,63}" required value={key} onChange={(e) => setKey(e.target.value)} hint="Kleinbuchstaben, Ziffern, Punkt, Unterstrich" />
          <Field label="Wert" hint="Text, Zahl oder JSON" required value={value} onChange={(e) => setValue(e.target.value)} />
          <Button type="submit" disabled={busy}>Speichern</Button>
          {error && <div className="sm:col-span-3"><Alert>{error}</Alert></div>}
        </form>
      )}
    </Card>
  );
}

const ACTION_LABEL: Record<string, string> = { created: "angelegt", updated: "geändert", deleted: "gelöscht" };
const OBJECT_LABEL: Record<string, string> = { asset: "Asset", interface: "Schnittstelle", ip_address: "IP-Adresse", fact: "Eigenschaft" };

function describeChange(field: string, change: unknown): string {
  const label = FIELD_LABEL[field] ?? field;
  if (change && typeof change === "object" && "old" in change && "new" in change) {
    const c = change as { old: unknown; new: unknown };
    return `${label}: ${formatValue(c.old)} → ${formatValue(c.new)}`;
  }
  return `${label}: ${formatValue(change)}`;
}

function HistoryTab({ assetId }: { assetId: string }) {
  const history = useQuery({
    queryKey: ["asset", assetId, "history"],
    queryFn: () => api.get<ChangeEvent[]>(`/assets/${assetId}/history`, { query: { limit: 200 } }),
  });
  return (
    <Card title="Historie">
      {history.error && <Alert>{errorMessage(history.error)}</Alert>}
      <ol className="flex flex-col gap-3">
        {history.data?.map((e) => (
          <li key={e.id} className="text-sm">
            <p>
              <span className="text-slate-600 tabular-nums dark:text-slate-400">{formatDateTime(e.occurred_at)}</span>{" "}
              <strong>{OBJECT_LABEL[e.object_type] ?? e.object_type} {ACTION_LABEL[e.action] ?? e.action}</strong>{" "}
              <span className="text-slate-600 dark:text-slate-400">von {e.username ?? (e.source === "discovery" ? "Discovery" : "System")}</span>
            </p>
            <ul className="ml-4 list-disc text-slate-700 dark:text-slate-300">
              {Object.entries(e.changes).map(([field, change]) => (
                <li key={field}>{describeChange(field, change)}</li>
              ))}
            </ul>
          </li>
        ))}
      </ol>
    </Card>
  );
}

export default function AssetDetailPage() {
  const { id = "" } = useParams();
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [params, setParams] = useSearchParams();
  // Rohdaten (alle Eigenschaften) erst auf Wunsch – die aufbereitete Ansicht steht darüber.
  const [showFacts, setShowFacts] = useState(false);
  const requested = params.get("bereich");
  const tab: Tab = TABS.some(([key]) => key === requested) ? (requested as Tab) : "overview";
  const setTab = (key: Tab) => setParams(key === "overview" ? {} : { bereich: key }, { replace: true });
  const detail = useQuery({ queryKey: ["asset", id], queryFn: () => api.get<AssetDetail>(`/assets/${id}`) });
  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["asset", id] });
  };
  const { error, run } = useRun();
  const report = useStartReport();

  if (detail.isPending) return <p className="text-sm">Wird geladen …</p>;
  if (detail.error) return <Alert>{errorMessage(detail.error)}</Alert>;
  const a = detail.data.asset;

  return (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <p className="text-sm"><Link to="/assets" className="text-sky-700 underline dark:text-sky-400">Assets</Link></p>
          <h1 className="text-2xl font-semibold tracking-tight">{a.name}</h1>
          <p className="mt-1 flex flex-wrap items-center gap-x-3 text-sm text-slate-600 dark:text-slate-400">
            <StatusDot health={healthOf(a)} withLabel />
            {a.last_seen_at && <span>zuletzt gesehen {formatDateTime(a.last_seen_at)}</span>}
          </p>
        </div>
        {admin && (
          <div className="flex gap-2">
            <Button variant="secondary" disabled={report.running} onClick={() => report.start({ scope: "asset", asset_id: a.id })}>
              PDF-Bericht
            </Button>
            <Link to={`/assets/${a.id}/bearbeiten`} className="inline-flex h-10 items-center rounded-lg border border-slate-300 px-4 text-sm hover:bg-slate-100 dark:border-slate-700 dark:hover:bg-slate-800">
              Bearbeiten
            </Link>
            <Button
              variant="danger"
              onClick={async () => {
                if (!(await confirmDialog({ title: `Asset ${a.name} löschen?`, message: "Schnittstellen, Adressen, Dienste und Zugänge werden mitgelöscht. Die Historie bleibt erhalten.", confirmLabel: "Löschen", danger: true }))) return;
                void run(async () => {
                  await api.delete(`/assets/${a.id}`);
                  await queryClient.invalidateQueries({ queryKey: ["assets"] });
                  navigate("/assets", { replace: true });
                });
              }}
            >
              Löschen
            </Button>
          </div>
        )}
      </div>
      {error && <Alert>{error}</Alert>}
      {report.error && <Alert>{report.error}</Alert>}
      {report.message && (
        <Alert kind={report.failed ? "error" : report.running ? "info" : "success"}>
          {report.message}{" "}
          {!report.running && !report.failed && (
            <>
              {report.reportId && <><a href={previewUrl(report.reportId)} target="_blank" rel="noopener noreferrer" className="underline">Ansehen</a>{" · "}</>}
              <Link to="/berichte" className="underline">Zu den Berichten</Link>
            </>
          )}
        </Alert>
      )}
      <div role="tablist" aria-label="Bereiche" className="-mx-1 flex gap-1 overflow-x-auto">
        {TABS.map(([key, label]) => (
          <button
            key={key}
            role="tab"
            type="button"
            aria-selected={tab === key}
            onClick={() => setTab(key)}
            className={`whitespace-nowrap rounded-lg px-3 py-2 text-sm ${tab === key ? "bg-slate-200 font-medium dark:bg-slate-800" : "hover:bg-slate-100 dark:hover:bg-slate-900"}`}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === "overview" && (
        <>
          <Overview detail={detail.data} />
          <NetworkTab detail={detail.data} admin={admin} refresh={refresh} />
        </>
      )}
      {tab === "doc" && (
        <>
          <DocTab assetId={a.id} admin={admin} />
          <LinkedRecords assetId={a.id} />
        </>
      )}
      {tab === "services" && (
        <>
          <ServicesCard assetId={a.id} admin={admin} />
          <AccessCard assetId={a.id} admin={admin} />
        </>
      )}
      {tab === "system" && (
        <>
          {a.asset_type === "home_assistant" ? <HomeAssistantInfo detail={detail.data} /> : <SystemTab detail={detail.data} />}
          <LinksCard assetId={a.id} />
          <SnmpCard assetId={a.id} admin={admin} />
          {SSH_TYPES.includes(a.asset_type) && <SshCard assetId={a.id} admin={admin} />}
          {showFacts ? (
            <FactsTab detail={detail.data} admin={admin} refresh={refresh} />
          ) : (
            <div>
              <Button variant="secondary" onClick={() => setShowFacts(true)}>
                Alle Eigenschaften anzeigen und bearbeiten ({detail.data.facts.length})
              </Button>
            </div>
          )}
        </>
      )}
      {tab === "history" && <HistoryTab assetId={a.id} />}
    </>
  );
}
