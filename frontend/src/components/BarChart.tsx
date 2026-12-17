/** Schlankes Balkendiagramm: eine Zeile je Wert, Balken als SVG (CSP-tauglich, ohne Inline-Styles). */
export default function BarChart({ data, label, caption }: { data: [string, number][]; label: string; caption?: string }) {
  const max = Math.max(1, ...data.map(([, v]) => v));
  return (
    <figure>
      <ul aria-label={`${label}: ${data.map(([k, v]) => `${k} ${v}`).join(", ")}`} role="img" className="flex flex-col gap-1.5">
        {data.map(([name, value]) => (
          <li key={name} className="grid grid-cols-[minmax(7rem,12rem)_1fr_2.5rem] items-center gap-3 text-sm">
            <span className="truncate text-right text-slate-700 dark:text-slate-300" title={name}>
              {name}
            </span>
            <svg viewBox="0 0 100 10" preserveAspectRatio="none" className="h-3 w-full" aria-hidden="true">
              <rect x="0" y="0" width="100" height="10" className="fill-slate-100 dark:fill-slate-800" />
              <rect x="0" y="0" width={Math.max(1.5, (value / max) * 100)} height="10" className="fill-cyan-700 dark:fill-cyan-500" />
            </svg>
            <span className="tabular-nums text-slate-600 dark:text-slate-400">{value}</span>
          </li>
        ))}
      </ul>
      {caption && <figcaption className="mt-3 text-xs text-slate-600 dark:text-slate-400">{caption}</figcaption>}
    </figure>
  );
}
