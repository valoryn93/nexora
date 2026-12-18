/** Standorte, Vorlagen und Einträge der frei definierbaren Dokumentation. */
import { useQuery } from "@tanstack/react-query";
import { api } from "./client";
import type { Site } from "./inventory";

export type FieldType =
  | "text" | "markdown" | "number" | "date" | "select" | "url" | "bool"
  | "asset" | "network" | "site" | "access" | "secret";

export const FIELD_TYPE_LABEL: Record<FieldType, string> = {
  text: "Text",
  markdown: "Langer Text (Markdown)",
  number: "Zahl",
  date: "Datum",
  select: "Auswahl",
  url: "Adresse (URL)",
  bool: "Ja/Nein",
  asset: "Verweis auf Asset",
  network: "Verweis auf Netz",
  site: "Verweis auf Standort",
  access: "Verweis auf Zugang",
  secret: "Geheimnis (verschlüsselt)",
};

export type FieldDef = {
  key: string;
  label: string;
  type: FieldType;
  required: boolean;
  options?: string[] | null;
  multiple?: boolean;
  expiry?: boolean;
  help?: string | null;
};

export type DocTemplate = {
  id: string;
  key: string;
  name: string;
  description: string | null;
  icon: string;
  fields: FieldDef[];
  builtin: boolean;
  position: number;
  record_count: number;
  version: number;
};

export type DocRecord = {
  id: string;
  template: { id: string; key: string; name: string; icon: string };
  title: string;
  site: { id: string; name: string } | null;
  values: Record<string, unknown>;
  secrets_set: string[];
  links: Record<string, { kind: string; name: string }>;
  pinned: boolean;
  updated_at: string;
  version: number;
};

export function useSites() {
  return useQuery({ queryKey: ["sites"], queryFn: () => api.get<Site[]>("/sites") });
}

export function useTemplates() {
  return useQuery({ queryKey: ["doc-templates"], queryFn: () => api.get<DocTemplate[]>("/doc-templates") });
}

/** Feldwert lesbar (ohne Markdown und ohne Geheimnisse). */
export function formatValue(field: FieldDef, value: unknown, links: DocRecord["links"]): string {
  if (value === null || value === undefined || value === "") return "–";
  switch (field.type) {
    case "bool":
      return value ? "ja" : "nein";
    case "date": {
      const text = String(value);
      return /^\d{4}-\d{2}-\d{2}$/.test(text) ? `${text.slice(8, 10)}.${text.slice(5, 7)}.${text.slice(0, 4)}` : text;
    }
    case "number":
      return typeof value === "number" ? value.toLocaleString("de-DE") : String(value);
    case "asset":
    case "network":
    case "site":
    case "access": {
      const ids = Array.isArray(value) ? value : [value];
      return ids.map((id) => links[String(id)]?.name ?? "(gelöscht)").join(", ");
    }
    default:
      return String(value);
  }
}

/** Ziel eines Verweises in der Oberfläche. */
export function linkTarget(kind: string, id: string): string | null {
  switch (kind) {
    case "asset":
      return `/assets/${id}`;
    case "network":
      return `/netze/${id}`;
    case "site":
      return "/standorte";
    case "access":
      return "/zugaenge";
    default:
      return null;
  }
}
