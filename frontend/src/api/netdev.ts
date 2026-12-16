/** Typen für SNMP, Verbindungen und Netzwerk-Clients. */
import type { AssetRef, AssetType } from "./inventory";

export type SnmpProfile = {
  id: string;
  name: string;
  snmp_version: "1" | "2c" | "3";
  username: string | null;
  auth_protocol: string | null;
  priv_protocol: string | null;
  used_by: number;
  version: number;
};

export type SnmpTarget = {
  asset: AssetRef;
  enabled: boolean;
  configured: boolean;
  profile_id: string | null;
  address: string | null;
  effective_address: string | null;
  port: number;
  read_fdb: boolean;
  last_run_at: string | null;
  last_status: "succeeded" | "partial" | "failed" | null;
  last_message: string | null;
  version: number;
};

export type SnmpProbe = {
  sys_name: string | null;
  sys_descr: string | null;
  sys_object_id: string | null;
  suggested_type: AssetType;
};

export type Suggestion = {
  address: string;
  name: string | null;
  description: string | null;
  mac: string | null;
  seen_at: { asset_id: string; asset_name: string; port: string }[];
};

export type Link = {
  direction: "local" | "remote";
  kind: "lldp" | "fdb";
  port: string | null;
  peer_asset_id: string | null;
  peer_name: string | null;
  peer_port: string | null;
  vlan_id: number | null;
  last_seen_at: string;
};

export type NetworkClient = {
  id: string;
  mac: string | null;
  address: string | null;
  hostname: string | null;
  vendor: string | null;
  interface: string | null;
  seen_via: "arp" | "dhcp-static" | "dhcp-dynamic" | "scan";
  open_ports: number[];
  asset_id: string | null;
  ignored: boolean;
  first_seen_at: string;
  last_seen_at: string;
};

export const SEEN_VIA_LABEL: Record<string, string> = {
  arp: "ARP",
  "dhcp-static": "DHCP (fest)",
  "dhcp-dynamic": "DHCP",
  scan: "Scan",
};

export const SNMP_STATUS_LABEL = { succeeded: "Erfolgreich", partial: "Unvollständig", failed: "Fehlgeschlagen" } as const;

export function snmpTone(status: SnmpTarget["last_status"]) {
  if (status === null) return "neutral" as const;
  return ({ succeeded: "good", partial: "warn", failed: "bad" } as const)[status];
}
