/** Asset-Detail: Netzwerkdaten, System (SSH) und SSH-Zugang. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, errorMessage } from "../api/client";
import { formatBytes } from "../api/discovery";
import { VALUE_SOURCE_LABEL, type AssetDetail } from "../api/inventory";
import {
  SSH_STATUS_LABEL,
  sshTone,
  type Container,
  type Package,
  type Port,
  type Service,
  type Target,
} from "../api/ssh";
import { SNMP_STATUS_LABEL, snmpTone, type Link as Link_, type SnmpTarget } from "../api/netdev";
import { Alert, Badge, Button, Card, DetailRow, Field, formatDateTime } from "../components/ui";

function facts(detail: AssetDetail): Record<string, unknown> {
  return Object.fromEntries(detail.facts.map((f) => [f.key, f.value]));
}

function SourceHint({ source }: { source: string | null }) {
  if (!source) return null;
  return <span className="ml-2 text-xs text-slate-600 dark:text-slate-400">({VALUE_SOURCE_LABEL[source] ?? source})</span>;
}

export function NetworkCard({ detail }: { detail: AssetDetail }) {
  const n = detail.network;
  return (
    <Card title="Netzwerk">
      <dl className="divide-y divide-slate-200 dark:divide-slate-800">
        <DetailRow label="Primäre Adresse">
          {n.primary_address ? (
            <>
              <span className="font-mono">{n.primary_address}</span>
              {n.interface && <span className="ml-2 text-xs text-slate-600 dark:text-slate-400">({n.interface})</span>}
            </>
          ) : (
            "–"
          )}
        </DetailRow>
        <DetailRow label="Subnetzmaske">
          {n.subnet_mask ? <span className="font-mono">{n.subnet_mask}</span> : "–"}
          {n.network && (
            <Link to={`/netze/${n.network.id}`} className="ml-2 text-sky-700 underline dark:text-sky-400">{n.network.name}</Link>
          )}
        </DetailRow>
        <DetailRow label="Gateway">
          {n.gateway ? <span className="font-mono">{n.gateway}</span> : "–"}
          <SourceHint source={n.gateway_source} />
        </DetailRow>
        <DetailRow label="DNS-Server">
          {n.dns_servers.length ? <span className="font-mono">{n.dns_servers.join(", ")}</span> : "–"}
          <SourceHint source={n.dns_source} />
        </DetailRow>
      </dl>
    </Card>
  );
}

function asList<T>(value: unknown): T[] {
  return Array.isArray(value) ? (value as T[]) : [];
}

function Packages({ assetId }: { assetId: string }) {
  const [q, setQ] = useState("");
  const [search, setSearch] = useState("");
  const [onlyUpdates, setOnlyUpdates] = useState(true);
  const packages = useQuery({
    queryKey: ["packages", assetId, search, onlyUpdates],
    queryFn: () => api.get<Package[]>(`/assets/${assetId}/packages`, { query: { q: search, upgradable: onlyUpdates ? "true" : undefined } }),
  });
  return (
    <Card title="Pakete">
      <form
        className="mb-3 flex flex-wrap items-end gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setSearch(q);
        }}
      >
        <Field label="Paket suchen" value={q} onChange={(e) => setQ(e.target.value)} />
        <Button type="submit" variant="secondary">Suchen</Button>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" className="h-4 w-4" checked={onlyUpdates} onChange={(e) => setOnlyUpdates(e.target.checked)} />
          Nur mit Update
        </label>
      </form>
      {packages.error && <Alert>{errorMessage(packages.error)}</Alert>}
      {packages.data?.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">Keine Pakete gefunden.</p>}
      <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
        {packages.data?.map((p) => (
          <li key={`${p.name}:${p.arch}`} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
            <span className="font-mono">{p.name}<span className="text-slate-500">:{p.arch}</span></span>
            <span className="flex flex-wrap items-center gap-2 font-mono text-xs">
              {p.version}
              {p.upgradable_to && <>→ {p.upgradable_to}</>}
              {p.security && <Badge tone="bad">Sicherheit</Badge>}
            </span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

type SnmpPort = { name: string; alias: string | null; admin: string; oper: string; speed_mbps: number | null };

function formatUptime(seconds: unknown): string {
  if (typeof seconds !== "number") return "–";
  const days = Math.floor(seconds / 86400);
  const hours = Math.floor((seconds % 86400) / 3600);
  return days > 0 ? `${days} Tage, ${hours} h` : `${hours} h`;
}

function SnmpInfo({ facts: f, ports }: { facts: Record<string, unknown>; ports: SnmpPort[] }) {
  const [all, setAll] = useState(false);
  const shown = all ? ports : ports.filter((p) => p.oper === "up");
  const vlans = (typeof f["snmp.vlans"] === "object" && f["snmp.vlans"]) ? Object.entries(f["snmp.vlans"] as Record<string, string>) : [];
  return (
    <>
      <Card title="Gerät (SNMP)">
        <dl className="divide-y divide-slate-200 dark:divide-slate-800">
          <DetailRow label="Beschreibung">{String(f["snmp.sys_descr"] ?? "–")}</DetailRow>
          <DetailRow label="Name">{String(f["snmp.sys_name"] ?? "–")}</DetailRow>
          <DetailRow label="Standort">{String(f["snmp.location"] ?? "–")}</DetailRow>
          <DetailRow label="Laufzeit">{formatUptime(f["snmp.uptime_seconds"])}</DetailRow>
          {vlans.length > 0 && <DetailRow label="VLANs">{vlans.map(([id, name]) => `${id} ${name}`).join(", ")}</DetailRow>}
        </dl>
      </Card>
      {ports.length > 0 && (
        <Card
          title={`Ports (${ports.filter((p) => p.oper === "up").length} von ${ports.length} aktiv)`}
          actions={
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" className="h-4 w-4" checked={all} onChange={(e) => setAll(e.target.checked)} />
              Alle Ports
            </label>
          }
        >
          <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
            {shown.map((p) => (
              <li key={p.name} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
                <span><span className="font-mono">{p.name}</span>{p.alias && <span className="ml-2 text-xs text-slate-600 dark:text-slate-400">{p.alias}</span>}</span>
                <span className="flex gap-1">
                  {p.speed_mbps ? <Badge>{p.speed_mbps >= 1000 ? `${p.speed_mbps / 1000} G` : `${p.speed_mbps} M`}</Badge> : null}
                  <Badge tone={p.oper === "up" ? "good" : p.admin === "down" ? "neutral" : "warn"}>{p.admin === "down" ? "deaktiviert" : p.oper}</Badge>
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}

export function LinksCard({ assetId }: { assetId: string }) {
  const links = useQuery({ queryKey: ["links", assetId], queryFn: () => api.get<Link_[]>(`/assets/${assetId}/links`) });
  const items = links.data ?? [];
  if (items.length === 0) return null;
  return (
    <Card title="Verbindungen">
      <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
        {items.map((l, i) => (
          <li key={`${l.port}-${l.peer_name}-${i}`} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
            <span>
              {l.direction === "local" ? (
                <>
                  <span className="font-mono">{l.port}</span> →{" "}
                  {l.peer_asset_id ? <Link to={`/assets/${l.peer_asset_id}`} className="text-sky-700 underline dark:text-sky-400">{l.peer_name}</Link> : <span className="font-mono">{l.peer_name ?? "?"}</span>}
                  {l.peer_port && <span className="ml-1 font-mono text-xs">({l.peer_port})</span>}
                </>
              ) : (
                <>
                  angeschlossen an{" "}
                  {l.peer_asset_id ? <Link to={`/assets/${l.peer_asset_id}`} className="text-sky-700 underline dark:text-sky-400">{l.peer_name}</Link> : l.peer_name}{" "}
                  <span className="font-mono">{l.peer_port}</span>
                  {l.port && <span className="ml-1 text-xs">(eigener Port {l.port})</span>}
                </>
              )}
            </span>
            <span className="flex gap-1">
              <Badge tone={l.kind === "lldp" ? "info" : "neutral"}>{l.kind === "lldp" ? "LLDP" : "MAC-Tabelle"}</Badge>
              {l.vlan_id !== null && <Badge>VLAN {l.vlan_id}</Badge>}
            </span>
          </li>
        ))}
      </ul>
    </Card>
  );
}

export function SnmpCard({ assetId, admin }: { assetId: string; admin: boolean }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const target = useQuery({ queryKey: ["snmp", "target", assetId], queryFn: () => api.get<SnmpTarget>(`/assets/${assetId}/snmp`) });
  const [error, setError] = useState<string | null>(null);
  const t = target.data;
  if (!t || !t.configured) return null;
  return (
    <Card title="SNMP-Zugang" actions={t.enabled ? <Badge tone={snmpTone(t.last_status)}>{t.last_status ? SNMP_STATUS_LABEL[t.last_status] : "Noch nicht abgefragt"}</Badge> : <Badge>Aus</Badge>}>
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      <dl className="divide-y divide-slate-200 dark:divide-slate-800">
        <DetailRow label="Ziel">{t.effective_address ? `${t.effective_address}:${t.port}` : "keine Adresse"}</DetailRow>
        {t.last_run_at && <DetailRow label="Letzte Abfrage">{formatDateTime(t.last_run_at)}</DetailRow>}
        {t.last_message && <DetailRow label="Ergebnis">{t.last_message}</DetailRow>}
      </dl>
      {admin && t.enabled && (
        <div className="mt-3">
          <Button
            onClick={async () => {
              setError(null);
              try {
                const { job_id } = await api.post<{ job_id: string }>(`/snmp/targets/${assetId}/run`);
                await queryClient.invalidateQueries({ queryKey: ["snmp"] });
                navigate(`/jobs/${job_id}`);
              } catch (err) {
                setError(errorMessage(err));
              }
            }}
          >
            Jetzt abfragen
          </Button>
        </div>
      )}
    </Card>
  );
}

export function SystemTab({ detail }: { detail: AssetDetail }) {
  const f = facts(detail);
  const services = asList<Service>(f["system.services"]);
  const ports = asList<Port>(f["system.ports"]);
  const containers = asList<Container>(f["docker.containers"]);
  const failed = services.filter((s) => s.active === "failed");
  const [allServices, setAllServices] = useState(false);
  const shown = allServices ? services : services.filter((s) => s.active === "active" || s.active === "failed");

  const snmpPorts = asList<SnmpPort>(f["snmp.ports"]);
  const hasSnmp = f["snmp.sys_descr"] !== undefined || snmpPorts.length > 0;
  if (f["system.os_name"] === undefined && f["system.packages_count"] === undefined) {
    if (hasSnmp) return <SnmpInfo facts={f} ports={snmpPorts} />;
    return (
      <Alert kind="info">
        Noch keine Systemdaten. Für dieses Asset unter <Link to="/ssh" className="underline">SSH</Link> oder{" "}
        <Link to="/snmp" className="underline">SNMP</Link> den Zugang einschalten und abfragen.
      </Alert>
    );
  }
  return (
    <>
      {hasSnmp && <SnmpInfo facts={f} ports={snmpPorts} />}
      <Card title="System">
        <dl className="divide-y divide-slate-200 dark:divide-slate-800">
          <DetailRow label="Betriebssystem">{String(f["system.os_name"] ?? "–")}</DetailRow>
          <DetailRow label="Kernel">{String(f["system.kernel"] ?? "–")}</DetailRow>
          <DetailRow label="Hostname">{String(f["system.hostname"] ?? "–")}</DetailRow>
          <DetailRow label="CPU / RAM">
            {String(f["system.cpu_count"] ?? "–")} CPU · {formatBytes(typeof f["system.memory_bytes"] === "number" ? f["system.memory_bytes"] : null)}
          </DetailRow>
          <DetailRow label="Pakete">{String(f["system.packages_count"] ?? "–")}</DetailRow>
          <DetailRow label="Updates">
            {String(f["system.upgradable_count"] ?? 0)}
            {Number(f["system.security_updates"] ?? 0) > 0 && (
              <span className="ml-2"><Badge tone="bad">{String(f["system.security_updates"])} Sicherheit</Badge></span>
            )}
          </DetailRow>
          {f["system.helper"] === "missing" && (
            <DetailRow label="nexora-helper">
              <Badge tone="warn">nicht eingerichtet</Badge>
              <span className="ml-2 text-xs">Ports ohne Prozesse, keine Docker-Daten.</span>
            </DetailRow>
          )}
        </dl>
      </Card>
      {failed.length > 0 && <Alert>Fehlgeschlagene Dienste: {failed.map((s) => s.name).join(", ")}</Alert>}
      <Packages assetId={detail.asset.id} />
      <Card
        title={`Dienste (${services.length})`}
        actions={
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="h-4 w-4" checked={allServices} onChange={(e) => setAllServices(e.target.checked)} />
            Auch inaktive
          </label>
        }
      >
        <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
          {shown.map((s) => (
            <li key={s.name} className="flex flex-wrap items-center justify-between gap-2 py-1.5">
              <span>
                <span className="font-mono">{s.name}</span>
                <span className="ml-2 text-xs text-slate-600 dark:text-slate-400">{s.description}</span>
              </span>
              <span className="flex gap-1">
                <Badge tone={s.active === "active" ? "good" : s.active === "failed" ? "bad" : "neutral"}>{s.sub}</Badge>
                {s.enabled === "enabled" && <Badge>Autostart</Badge>}
              </span>
            </li>
          ))}
        </ul>
      </Card>
      <Card title={`Offene Ports (${ports.length})`}>
        <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
          {ports.map((p) => (
            <li key={`${p.proto}-${p.address}-${p.port}`} className="flex justify-between gap-2 py-1.5 font-mono">
              <span>{p.proto}/{p.port}</span>
              <span className="text-xs">{p.address}{p.process ? ` · ${p.process}` : ""}</span>
            </li>
          ))}
        </ul>
      </Card>
      {"docker.containers" in f && (
        <Card title={`Docker-Container (${containers.length})`}>
          <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
            {containers.map((c) => (
              <li key={c.name} className="flex flex-col gap-1 py-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="font-mono">{c.name}</span>
                  <Badge tone={c.state === "running" ? "good" : "neutral"}>{c.status || c.state}</Badge>
                </div>
                <span className="text-xs text-slate-600 dark:text-slate-400">
                  {c.image}
                  {c.compose_project && ` · Compose: ${c.compose_project}`}
                  {c.ports && ` · ${c.ports}`}
                </span>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </>
  );
}

export function SshCard({ assetId, admin }: { assetId: string; admin: boolean }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const target = useQuery({ queryKey: ["ssh", "target", assetId], queryFn: () => api.get<Target>(`/assets/${assetId}/ssh`) });
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [address, setAddress] = useState("");
  const [port, setPort] = useState("22");

  const act = async (action: () => Promise<unknown>) => {
    setError(null);
    try {
      await action();
      await queryClient.invalidateQueries({ queryKey: ["ssh"] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };
  const t = target.data;
  if (!t) return target.error ? <Alert>{errorMessage(target.error)}</Alert> : null;

  const save = (e: FormEvent) => {
    e.preventDefault();
    void act(async () => {
      await api.patch(`/ssh/targets/${assetId}`, { address: address.trim() || null, port: Number(port) }, { headers: { "If-Match": `"${t.version}"` } });
      setEditing(false);
    });
  };

  return (
    <Card
      title="SSH-Zugang"
      actions={t.enabled ? <Badge tone={sshTone(t.last_status)}>{t.last_status ? SSH_STATUS_LABEL[t.last_status] : "Noch nicht abgefragt"}</Badge> : <Badge>Aus</Badge>}
    >
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      <dl className="divide-y divide-slate-200 dark:divide-slate-800">
        <DetailRow label="Ziel">{t.effective_address ? `${t.username}@${t.effective_address}:${t.port}` : "keine Adresse"}</DetailRow>
        <DetailRow label="Hostkey">
          {t.host_key_fingerprint ? <span className="break-all font-mono text-xs">{t.host_key_fingerprint}</span> : "noch nicht bestätigt"}
        </DetailRow>
        {t.last_run_at && <DetailRow label="Letzte Abfrage">{formatDateTime(t.last_run_at)}</DetailRow>}
        {t.last_message && <DetailRow label="Ergebnis">{t.last_message}</DetailRow>}
      </dl>
      {admin && t.pending_fingerprint && (
        <div className="mt-3 flex flex-col gap-2 rounded-lg border border-amber-300 p-3 text-sm dark:border-amber-800">
          <p>Neuer Hostkey: <span className="break-all font-mono text-xs">{t.pending_fingerprint}</span></p>
          <p className="text-xs">Mit der Ausgabe des Setup-Skripts oder von <code>ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub</code> vergleichen.</p>
          <div>
            <Button onClick={() => act(() => api.post(`/ssh/targets/${assetId}/confirm-hostkey`, { fingerprint: t.pending_fingerprint }))}>Hostkey bestätigen</Button>
          </div>
        </div>
      )}
      {admin && (
        <div className="mt-4 flex flex-wrap gap-2">
          {!t.enabled ? (
            <Button onClick={() => act(() => api.post("/ssh/targets/enable", { asset_ids: [assetId], enabled: true }))}>SSH einschalten</Button>
          ) : (
            <>
              <Button
                onClick={() =>
                  act(async () => {
                    const { job_id } = await api.post<{ job_id: string }>(`/ssh/targets/${assetId}/run`);
                    navigate(`/jobs/${job_id}`);
                  })
                }
              >
                Jetzt abfragen
              </Button>
              <Button variant="secondary" onClick={() => { setAddress(t.address ?? ""); setPort(String(t.port)); setEditing(!editing); }}>Adresse/Port</Button>
              <Button variant="ghost" onClick={() => act(() => api.post("/ssh/targets/enable", { asset_ids: [assetId], enabled: false }))}>Ausschalten</Button>
            </>
          )}
        </div>
      )}
      {editing && (
        <form onSubmit={save} className="mt-3 grid gap-3 sm:grid-cols-3 items-end">
          <Field label="Adresse" hint="Leer = primäre IP-Adresse" value={address} onChange={(e) => setAddress(e.target.value)} />
          <Field label="Port" type="number" min={1} max={65535} value={port} onChange={(e) => setPort(e.target.value)} />
          <div className="flex items-end"><Button type="submit">Speichern</Button></div>
        </form>
      )}
    </Card>
  );
}
