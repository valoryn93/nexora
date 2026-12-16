/** Typen, Beschriftungen und Hilfstexte für die Discovery (Proxmox VE, PBS). */
import type { AssetRef } from "./inventory";

export type SourceKind = "pve" | "pbs" | "opnsense" | "homeassistant";
export type TlsMode = "pinned" | "system_ca" | "none";
export type RunStatus = "succeeded" | "partial" | "failed";
export type CandidateStatus = "pending" | "ignored";

export const SOURCE_KIND_LABEL: Record<SourceKind, string> = {
  pve: "Proxmox VE",
  pbs: "Proxmox Backup Server",
  opnsense: "OPNsense",
  homeassistant: "Home Assistant",
};

export const DEFAULT_PORT: Record<SourceKind, number> = { pve: 8006, pbs: 8007, opnsense: 443, homeassistant: 8123 };

export const RUN_STATUS_LABEL: Record<RunStatus, string> = {
  succeeded: "Erfolgreich",
  partial: "Unvollständig",
  failed: "Fehlgeschlagen",
};

export const CANDIDATE_TYPE_LABEL: Record<string, string> = {
  pve_node: "Proxmox-Host",
  vm: "Virtuelle Maschine",
  lxc: "LXC-Container",
  pbs: "Proxmox Backup Server",
  firewall: "Firewall",
  home_assistant: "Home Assistant",
};

export type Source = {
  id: string;
  name: string;
  kind: SourceKind;
  base_url: string;
  token_id: string;
  tls_mode: TlsMode;
  tls_fingerprint: string | null;
  enabled: boolean;
  interval_minutes: number;
  auto_accept: boolean;
  last_run_at: string | null;
  last_status: RunStatus | null;
  last_message: string | null;
  last_summary: Record<string, unknown> | null;
  pending_candidates: number;
  version: number;
};

export type Probe = {
  base_url: string;
  fingerprint: string;
  subject: string;
  issuer: string;
  not_before: string;
  not_after: string;
  self_signed: boolean;
  trusted_by_system: boolean;
  system_error: string | null;
};

export type Candidate = {
  id: string;
  source_id: string;
  source_name: string;
  external_key: string;
  asset_type: string;
  name: string;
  status: CandidateStatus;
  hostname: string | null;
  addresses: string[];
  macs: string[];
  facts: Record<string, unknown>;
  suggested_asset: AssetRef | null;
  suggestion_reason: string | null;
  first_seen_at: string;
  last_seen_at: string;
};

export type Backup = {
  count: number;
  last_at: string | null;
  verify: "ok" | "failed" | "none";
  protected: boolean;
  size_bytes: number | null;
  datastore: string | null;
  namespace: string | null;
  locations: string[];
  checked_at: string;
};

export function isBackup(value: unknown): value is Backup {
  return (
    typeof value === "object" &&
    value !== null &&
    typeof (value as Backup).count === "number" &&
    typeof (value as Backup).checked_at === "string"
  );
}

export function formatInterval(minutes: number): string {
  if (minutes === 0) return "nur manuell";
  if (minutes % 1440 === 0) return `alle ${minutes / 1440} Tag(e)`;
  if (minutes % 60 === 0) return `alle ${minutes / 60} h`;
  return `alle ${minutes} min`;
}

export function formatBytes(value: number | null | undefined): string {
  if (value === null || value === undefined) return "–";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit += 1;
  }
  return `${size.toLocaleString("de-DE", { maximumFractionDigits: unit === 0 ? 0 : 1 })} ${units[unit]}`;
}

/** Befehle zum Anlegen eines reinen Lese-Tokens (auf dem Host als root auszuführen). */
export function tokenCommands(kind: SourceKind): string {
  if (kind === "homeassistant") {
    return [
      "In Home Assistant: Profil (unten links) → Sicherheit → Langlebige Zugangstoken → Token erstellen",
      "Name z. B. „Nexora“; den angezeigten Token hier als Token eintragen.",
      "Für Bereiche und Geräte braucht das Token einen Administrator-Benutzer.",
      "Ohne Admin-Rechte liest Nexora nur Version, Integrationen und Entitäten.",
    ].join("\n");
  }
  if (kind === "opnsense") {
    return [
      "System → Zugang → Benutzer: Benutzer „nexora“ anlegen (Anmeldung an der Oberfläche nicht nötig)",
      "Effektive Rechte nur lesend vergeben:",
      "  • Status: Schnittstellenübersicht (Interfaces: Overview)",
      "  • Diagnose: ARP-Tabelle",
      "  • DHCP-Leases des verwendeten Dienstes (Dnsmasq, Kea oder ISC)",
      "  • optional: System: Firmware (nur für die Versionsanzeige)",
      "Beim Benutzer unter „API-Schlüssel“ einen Schlüssel erzeugen; die Datei enthält key und secret.",
    ].join("\n");
  }
  if (kind === "pve") {
    return [
      "pveum user add nexora@pve --comment 'Nexora Discovery (nur lesend)'",
      "pveum acl modify / --users nexora@pve --roles PVEAuditor",
      "pveum user token add nexora@pve discovery --privsep 1",
      "pveum acl modify / --tokens 'nexora@pve!discovery' --roles PVEAuditor",
    ].join("\n");
  }
  return [
    "proxmox-backup-manager user create nexora@pbs --comment 'Nexora Discovery (nur lesend)'",
    "proxmox-backup-manager acl update / Audit --auth-id nexora@pbs",
    "proxmox-backup-manager user generate-token nexora@pbs discovery",
    "proxmox-backup-manager acl update / Audit --auth-id 'nexora@pbs!discovery'",
  ].join("\n");
}

export function fingerprintCommand(kind: SourceKind): string {
  if (kind === "homeassistant") return "openssl s_client -connect <host>:8123 </dev/null | openssl x509 -noout -fingerprint -sha256";
  if (kind === "opnsense") return "openssl x509 -in /var/etc/cert.pem -noout -fingerprint -sha256";
  return kind === "pve"
    ? "openssl x509 -in /etc/pve/local/pve-ssl.pem -noout -fingerprint -sha256"
    : "proxmox-backup-manager cert info | grep -i fingerprint";
}
