/** Statusampel eines Assets: Farbe plus Text (nie Farbe allein). */
export type Health = "ok" | "stale" | "missing" | "inactive" | "unknown";

export const HEALTH_LABEL: Record<Health, string> = {
  ok: "erreichbar",
  stale: "länger nicht gesehen",
  missing: "fehlt",
  inactive: "inaktiv",
  unknown: "unbekannt",
};

const DOT: Record<Health, string> = {
  ok: "bg-emerald-600 dark:bg-emerald-500",
  stale: "bg-amber-500 dark:bg-amber-400",
  missing: "bg-red-600 dark:bg-red-500",
  inactive: "bg-slate-300 dark:bg-slate-600",
  unknown: "bg-slate-400 dark:bg-slate-500",
};

export default function StatusDot({ health, withLabel = false }: { health: Health; withLabel?: boolean }) {
  const label = HEALTH_LABEL[health] ?? health;
  return (
    <span className="inline-flex items-center gap-1.5" title={label}>
      <span aria-hidden="true" className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${DOT[health] ?? DOT.unknown}`} />
      {withLabel ? <span className="text-sm">{label}</span> : <span className="sr-only">{label}</span>}
    </span>
  );
}

/** Gleiche Regel wie im Backend (services/assets.py: health). */
export function healthOf(asset: { status: string; last_seen_at: string | null }, now = Date.now()): Health {
  if (asset.status === "missing") return "missing";
  if (asset.status === "inactive" || asset.status === "retired") return "inactive";
  if (!asset.last_seen_at) return "unknown";
  return now - Date.parse(asset.last_seen_at) <= 24 * 3600 * 1000 ? "ok" : "stale";
}
