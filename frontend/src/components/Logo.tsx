/** Nexora-Logo: ein „N“ aus vier verbundenen Knoten (Netz und Dokumentation). */
export function LogoMark({ className = "h-8 w-8", title = "Nexora" }: { className?: string; title?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} role="img" aria-label={title}>
      <rect width="32" height="32" rx="8" fill="#0e7490" />
      <path d="M10 22V10l12 12V10" fill="none" stroke="#ffffff" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="10" cy="22" r="2.7" fill="#67e8f9" />
      <circle cx="10" cy="10" r="2.7" fill="#ffffff" />
      <circle cx="22" cy="22" r="2.7" fill="#ffffff" />
      <circle cx="22" cy="10" r="2.7" fill="#67e8f9" />
    </svg>
  );
}

export function Logo() {
  return (
    <span className="flex items-center gap-2">
      <LogoMark />
      <span className="text-xl font-semibold tracking-tight">Nexora</span>
    </span>
  );
}
