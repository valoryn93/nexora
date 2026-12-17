/** Ringdiagramm mit Legende (Werte und Anteile) – CSP-tauglich: Farben als SVG-Klassen.
 *
 * Farben in fester Reihenfolge (kategoriale Referenzpalette, hell/dunkel geprüft);
 * mehr als sieben Einträge werden zu „Sonstige“ zusammengefasst.
 * Die Legende mit Zahlen ist zugleich die Tabellenansicht; der Tooltip kommt aus <title>.
 */
import { useState } from "react";

const SERIES = [
  { fill: "fill-[#257de0] dark:fill-[#338ced]", bg: "bg-[#257de0] dark:bg-[#338ced]" },
  { fill: "fill-[#f47230] dark:fill-[#e76624]", bg: "bg-[#f47230] dark:bg-[#e76624]" },
  { fill: "fill-[#00b894] dark:fill-[#00a888]", bg: "bg-[#00b894] dark:bg-[#00a888]" },
  { fill: "fill-[#f2a600] dark:fill-[#d28e05]", bg: "bg-[#f2a600] dark:bg-[#d28e05]" },
  { fill: "fill-[#ee7fac] dark:fill-[#e24d8b]", bg: "bg-[#ee7fac] dark:bg-[#e24d8b]" },
  { fill: "fill-[#008a17] dark:fill-[#0aac23]", bg: "bg-[#008a17] dark:bg-[#0aac23]" },
  { fill: "fill-[#6a4ce2] dark:fill-[#9887ef]", bg: "bg-[#6a4ce2] dark:bg-[#9887ef]" },
] as const;
const OTHER = { fill: "fill-slate-400 dark:fill-slate-500", bg: "bg-slate-400 dark:bg-slate-500" };

export type Tone = { fill: string; bg: string };
export const STATUS_TONE: Record<string, Tone> = {
  ok: { fill: "fill-emerald-600 dark:fill-emerald-500", bg: "bg-emerald-600 dark:bg-emerald-500" },
  stale: { fill: "fill-amber-500 dark:fill-amber-400", bg: "bg-amber-500 dark:bg-amber-400" },
  missing: { fill: "fill-red-600 dark:fill-red-500", bg: "bg-red-600 dark:bg-red-500" },
  unknown: { fill: "fill-slate-400 dark:fill-slate-500", bg: "bg-slate-400 dark:bg-slate-500" },
  inactive: { fill: "fill-slate-300 dark:fill-slate-700", bg: "bg-slate-300 dark:bg-slate-700" },
};

export type Slice = { key: string; label: string; value: number; tone?: Tone };

function arc(cx: number, cy: number, r: number, start: number, end: number): string {
  const point = (a: number) => [cx + r * Math.sin(a), cy - r * Math.cos(a)] as const;
  const [x1, y1] = point(start);
  const [x2, y2] = point(end);
  const large = end - start > Math.PI ? 1 : 0;
  return `M ${cx} ${cy} L ${x1.toFixed(3)} ${y1.toFixed(3)} A ${r} ${r} 0 ${large} 1 ${x2.toFixed(3)} ${y2.toFixed(3)} Z`;
}

/** Fasst kleine Einträge zu „Sonstige“ zusammen, damit keine Farbe doppelt vorkommt. */
export function foldSlices(slices: Slice[], max = SERIES.length): Slice[] {
  if (slices.length <= max) return slices;
  const head = slices.slice(0, max - 1);
  const rest = slices.slice(max - 1).reduce((sum, s) => sum + s.value, 0);
  return [...head, { key: "__other", label: "Sonstige", value: rest, tone: OTHER }];
}

export default function PieChart({ data, label, caption }: { data: Slice[]; label: string; caption?: string }) {
  const [active, setActive] = useState<string | null>(null);
  const slices = foldSlices(data.filter((d) => d.value > 0));
  const total = slices.reduce((sum, s) => sum + s.value, 0);
  const tone = (s: Slice, i: number) => s.tone ?? SERIES[i] ?? OTHER;
  const percent = (v: number) => (total ? Math.round((v / total) * 100) : 0);
  let angle = 0;
  return (
    <figure className="flex flex-col items-center gap-4">
      <svg viewBox="0 0 100 100" className="h-36 w-36 shrink-0" role="img" aria-label={`${label}: ${slices.map((s) => `${s.label} ${s.value}`).join(", ")}`}>
        {slices.length === 1 && slices[0] ? (
          <circle cx="50" cy="50" r="48" className={tone(slices[0], 0).fill}>
            <title>{`${slices[0].label}: ${slices[0].value} (100 %)`}</title>
          </circle>
        ) : (
          slices.map((s, i) => {
            const start = angle;
            angle += (s.value / total) * Math.PI * 2;
            return (
              <path
                key={s.key}
                d={arc(50, 50, active === s.key ? 49.5 : 48, start, angle)}
                className={`${tone(s, i).fill} stroke-white stroke-[1.5] transition-opacity dark:stroke-slate-950 ${active && active !== s.key ? "opacity-40" : ""}`}
                onMouseEnter={() => setActive(s.key)}
                onMouseLeave={() => setActive(null)}
              >
                <title>{`${s.label}: ${s.value} (${percent(s.value)} %)`}</title>
              </path>
            );
          })
        )}
        <circle cx="50" cy="50" r="29" className="fill-white dark:fill-slate-950" />
        <text x="50" y="49" textAnchor="middle" className="fill-slate-900 text-[15px] font-semibold dark:fill-slate-100">{total}</text>
        <text x="50" y="61" textAnchor="middle" className="fill-slate-500 text-[7px] dark:fill-slate-400">gesamt</text>
      </svg>
      <figcaption className="w-full min-w-0">
        <ul className="flex flex-col gap-1 text-sm">
          {slices.map((s, i) => (
            <li
              key={s.key}
              className={`flex items-center gap-2 rounded px-1 ${active === s.key ? "bg-slate-100 dark:bg-slate-800" : ""}`}
              onMouseEnter={() => setActive(s.key)}
              onMouseLeave={() => setActive(null)}
            >
              <span aria-hidden="true" className={`h-2.5 w-2.5 shrink-0 rounded-sm ${tone(s, i).bg}`} />
              <span className="min-w-0 flex-1 truncate text-slate-700 dark:text-slate-300" title={s.label}>{s.label}</span>
              <span className="tabular-nums text-slate-900 dark:text-slate-100">{s.value}</span>
              <span className="w-10 text-right tabular-nums text-xs text-slate-500 dark:text-slate-400">{percent(s.value)} %</span>
            </li>
          ))}
        </ul>
        {caption && <p className="mt-3 text-xs text-slate-600 dark:text-slate-400">{caption}</p>}
      </figcaption>
    </figure>
  );
}
