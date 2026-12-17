/** Dokumentation, Dienste, Zugangsreferenzen und Hinweise. */

export type AssetLink = { id: string; name: string; asset_type: string };

export type AssetDocument = { content: string; updated_at: string | null; version: number };

export type ServiceEntry = {
  id: string;
  asset: AssetLink;
  name: string;
  url: string | null;
  port: number | null;
  protocol: "tcp" | "udp" | "http" | "https" | null;
  description: string | null;
  version: number;
};

export type AccessEntry = {
  id: string;
  asset: AssetLink | null;
  name: string;
  username: string | null;
  url: string | null;
  storage_location: string | null;
  notes: string | null;
  has_password: boolean;
  version: number;
};

export type HomelabWarning = {
  code: string;
  severity: "critical" | "warning";
  message: string;
  asset_id: string | null;
  asset_name: string | null;
};

/** Nur http(s)-Adressen werden als Link dargestellt. */
export function safeHref(url: string | null): string | null {
  if (!url) return null;
  try {
    const parsed = new URL(url);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? parsed.href : null;
  } catch {
    return null;
  }
}
