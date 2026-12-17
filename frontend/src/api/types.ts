export type Role = "admin" | "readonly";

export type Me = {
  id: string;
  username: string;
  display_name: string;
  role: Role;
  must_change_password: boolean;
  totp_enabled: boolean;
  can_reveal_secrets?: boolean;
};

export type LoginResponse = { status: "ok" | "totp_required"; user: Me | null };
export type MfaResponse = { status: "ok"; user: Me; remaining_recovery_codes: number | null };

export type User = {
  id: string;
  username: string;
  display_name: string;
  role: Role;
  is_active: boolean;
  must_change_password: boolean;
  totp_enabled: boolean;
  can_reveal_secrets: boolean;
  locked: boolean;
  last_login_at: string | null;
  created_at: string;
  version: number;
};

export type CreatedUser = { user: User; temporary_password: string };
export type TemporaryPassword = { temporary_password: string };

export type SessionInfo = {
  id: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  ip: string | null;
  user_agent: string | null;
  current: boolean;
};

export type TotpSetup = { secret: string; uri: string; qr_data_uri: string };
export type RecoveryCodes = { recovery_codes: string[] };

export type AuditEvent = {
  id: number;
  occurred_at: string;
  user_id: string | null;
  username: string | null;
  action: string;
  object_type: string | null;
  object_id: string | null;
  ip: string | null;
  details: Record<string, unknown>;
};

export type AuditPage = { items: AuditEvent[]; next_cursor: number | null };

export const ROLE_LABEL: Record<Role, string> = {
  admin: "Administrator",
  readonly: "Nur lesen",
};
