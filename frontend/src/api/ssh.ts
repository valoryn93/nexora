/** Typen und Beschriftungen der SSH-Discovery. */
import type { AssetRef } from "./inventory";

export type SshStatus = "succeeded" | "partial" | "failed" | "hostkey";

export const SSH_STATUS_LABEL: Record<SshStatus, string> = {
  succeeded: "Erfolgreich",
  partial: "Unvollständig",
  failed: "Fehlgeschlagen",
  hostkey: "Hostkey bestätigen",
};

export function sshTone(status: SshStatus | null) {
  if (status === null) return "neutral" as const;
  return ({ succeeded: "good", partial: "warn", failed: "bad", hostkey: "warn" } as const)[status];
}

export type Identity = { public_key: string; fingerprint: string; created_at: string };

export type Setup = {
  source: string | null;
  default_source: string | null;
  script: string | null;
  helper: string;
};

export type Target = {
  asset: AssetRef;
  enabled: boolean;
  configured: boolean;
  address: string | null;
  effective_address: string | null;
  port: number;
  username: string;
  host_key_fingerprint: string | null;
  pending_fingerprint: string | null;
  last_run_at: string | null;
  last_status: SshStatus | null;
  last_message: string | null;
  version: number;
};

export type SshSettings = { interval_minutes: number; last_enqueued_at: string | null };

export type Package = {
  name: string;
  arch: string;
  version: string;
  upgradable_to: string | null;
  upgrade_origin: string | null;
  security: boolean;
};

export type Service = { name: string; active: string; sub: string; enabled: string; description: string };
export type Port = { proto: string; address: string; port: number; process: string | null };
export type Container = {
  name: string;
  image: string;
  state: string;
  status: string;
  ports: string;
  compose_project: string | null;
  compose_service: string | null;
};
