import type { Health } from "../components/StatusDot";
/** Typen und Beschriftungen für Bestand und Jobs. */

export type AssetType =
  | "pve_node" | "lxc" | "vm" | "pbs" | "server" | "nas" | "router" | "firewall" | "switch"
  | "access_point" | "home_assistant" | "client" | "printer" | "iot" | "ups" | "other";
export type AssetStatus = "active" | "inactive" | "missing" | "retired";
export type Source = "manual" | "discovery";

export const ASSET_TYPE_LABEL: Record<AssetType, string> = {
  pve_node: "Proxmox-Host",
  lxc: "LXC-Container",
  vm: "Virtuelle Maschine",
  pbs: "Proxmox Backup Server",
  server: "Server",
  nas: "NAS",
  router: "Router",
  firewall: "Firewall",
  switch: "Switch",
  access_point: "Access Point",
  home_assistant: "Home Assistant",
  client: "Client",
  printer: "Drucker",
  iot: "IoT-Gerät",
  ups: "USV",
  other: "Sonstiges",
};

export const ASSET_STATUS_LABEL: Record<AssetStatus, string> = {
  active: "Aktiv",
  inactive: "Inaktiv",
  missing: "Nicht mehr gesehen",
  retired: "Ausgemustert",
};

export const FIELD_LABEL: Record<string, string> = {
  name: "Name",
  asset_type: "Typ",
  status: "Status",
  parent_id: "Läuft auf",
  connected_to_id: "Verbunden mit",
  hostname: "Hostname",
  description: "Beschreibung",
  role: "Funktion",
  site_id: "Standort",
  location: "Ort",
  kind: "Netzart",
  dns_suffix: "DNS-Suffix",
  dhcp_range: "DHCP-Bereich",
  ipv6_prefix: "IPv6-Präfix",
  manufacturer: "Hersteller",
  model: "Modell",
  serial_number: "Seriennummer",
  tags: "Tags",
  vlan_id: "VLAN",
  cidr: "Netz",
  gateway: "Gateway",
  purpose: "Zweck",
  mac: "MAC",
  mtu: "MTU",
  vlan_ids: "VLANs",
  bridge: "Bridge",
  address: "Adresse",
  is_primary: "Primär",
};

export type Asset = {
  id: string;
  name: string;
  asset_type: AssetType;
  status: AssetStatus;
  parent_id: string | null;
  connected_to_id: string | null;
  hostname: string | null;
  description: string | null;
  role: string | null;
  site_id: string | null;
  location: string | null;
  manufacturer: string | null;
  model: string | null;
  serial_number: string | null;
  tags: string[];
  source: Source;
  locked_fields: string[];
  last_seen_at: string | null;
  created_at: string;
  updated_at: string;
  version: number;
};

export type AssetRef = { id: string; name: string; asset_type: AssetType };
/** Eintrag der Assetliste mit Zusatzangaben für die Tabelle. */
export type AssetListItem = Asset & {
  primary_address?: string | null;
  os?: string | null;
  parent_name?: string | null;
  connected_to_name?: string | null;
  site_name?: string | null;
  health?: Health;
};
export type AssetPage = { items: AssetListItem[]; next_cursor: string | null };

export type Interface = {
  id: string;
  name: string;
  mac: string | null;
  mtu: number | null;
  vlan_ids: number[];
  bridge: string | null;
  description: string | null;
  source: Source;
};

export type Address = {
  id: string;
  interface_id: string;
  address: string;
  network_id: string | null;
  is_primary: boolean;
  source: Source;
  conflicts: string[];
};

export type Fact = { key: string; value: unknown; source: Source; collected_at: string };

export type NetworkSummary = {
  primary_address: string | null;
  interface: string | null;
  network: { id: string; name: string; cidr: string } | null;
  subnet: string | null;
  subnet_mask?: string | null;
  prefix_length?: number | null;
  gateway: string | null;
  gateway_source: "system" | "pve" | "network" | null;
  dns_servers: string[];
  dns_source: "system" | "pve" | "network" | null;
};

export const VALUE_SOURCE_LABEL: Record<string, string> = {
  system: "vom System",
  pve: "aus Proxmox",
  network: "aus dem Netz",
  host: "vom Proxmox-Host",
};

export type AssetDetail = {
  asset: Asset;
  network: NetworkSummary;
  parent: AssetRef | null;
  children: AssetRef[];
  connected_to?: AssetRef | null;
  connected?: AssetRef[];
  interfaces: Interface[];
  addresses: Address[];
  facts: Fact[];
};

export type ChangeEvent = {
  id: number;
  occurred_at: string;
  object_type: string;
  object_id: string;
  action: string;
  changes: Record<string, unknown>;
  source: Source;
  username: string | null;
};

export type NetworkKind = "management" | "server" | "clients" | "iot" | "dmz" | "guest" | "vpn" | "wan" | "other";

export const NETWORK_KIND_LABEL: Record<NetworkKind, string> = {
  management: "Management",
  server: "Server",
  clients: "Clients",
  iot: "IoT",
  dmz: "DMZ",
  guest: "Gast",
  vpn: "VPN",
  wan: "WAN",
  other: "Sonstiges",
};

export type Site = {
  id: string;
  name: string;
  address: string | null;
  description: string | null;
  asset_count: number;
  network_count: number;
  version: number;
};

export type Network = {
  id: string;
  name: string;
  vlan_id: number | null;
  cidr: string;
  gateway: string | null;
  dns_servers: string[];
  purpose: string | null;
  description: string | null;
  site_id: string | null;
  kind: NetworkKind | null;
  dns_suffix: string | null;
  dhcp_range: string | null;
  ipv6_prefix: string | null;
  address_count: number;
  capacity: number;
  version: number;
};

export type NetworkDetail = {
  network: Network;
  addresses: { address: string; asset: AssetRef; interface: string; is_primary: boolean }[];
};

export type JobStatus = "queued" | "running" | "succeeded" | "failed" | "cancelled" | "interrupted";

export const JOB_STATUS_LABEL: Record<JobStatus, string> = {
  queued: "Wartet",
  running: "Läuft",
  succeeded: "Erfolgreich",
  failed: "Fehlgeschlagen",
  cancelled: "Abgebrochen",
  interrupted: "Unterbrochen",
};

export type Job = {
  id: string;
  kind: string;
  label: string;
  status: JobStatus;
  payload: Record<string, unknown>;
  idempotent: boolean;
  attempts: number;
  max_attempts: number;
  progress: number;
  cancel_requested: boolean;
  worker_id: string | null;
  error: string | null;
  result: Record<string, unknown> | null;
  created_at: string;
  run_after: string;
  started_at: string | null;
  finished_at: string | null;
};

export type JobPage = { items: Job[]; next_cursor: string | null };
export type JobLog = { id: number; logged_at: string; level: string; message: string };
export type JobDetail = { job: Job; logs: JobLog[] };
export type JobKind = { kind: string; label: string; idempotent: boolean; manual: boolean };

export type SystemStatus = {
  version: string;
  workers: { worker_id: string; hostname: string; version: string; started_at: string; last_seen_at: string; current_job_id: string | null }[];
  queued_jobs: number;
  running_jobs: number;
  oldest_queued_seconds: number | null;
  failed_jobs_24h: number;
  schedules: { name: string; kind: string; label: string; interval_seconds: number; enabled: boolean; last_enqueued_at: string | null }[];
};

export type Summary = {
  os_counts?: Record<string, number>;
  update_available?: string | null;
  health_counts?: Partial<Record<Health, number>>;
  sources?: number;
  reports?: number;
  assets_by_type: Partial<Record<AssetType, number>>;
  networks: number;
  workers_online: number;
  failed_jobs_24h: number;
  missing_assets: number;
  pending_candidates: number;
  failed_sources: number;
  unknown_clients: number;
};

export function formatValue(value: unknown): string {
  if (value === null || value === undefined || value === "") return "–";
  if (Array.isArray(value)) return value.length ? value.join(", ") : "–";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}
