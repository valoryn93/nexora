import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router";
import { ROLE_LABEL } from "../api/types";
import { LogoMark, Logo } from "./Logo";
import { useAuth } from "../auth/AuthContext";
import { applyTheme, loadTheme, nextTheme, saveTheme, type Theme } from "../theme";
import GlobalSearch from "./GlobalSearch";

const THEME_LABEL: Record<Theme, string> = {
  system: "Design: System",
  light: "Design: Hell",
  dark: "Design: Dunkel",
};

export function ThemeToggle() {
  const [theme, setTheme] = useState<Theme>(() => loadTheme());

  useEffect(() => {
    applyTheme(theme);
    if (theme !== "system" || typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const onChange = () => applyTheme("system");
    media.addEventListener("change", onChange);
    return () => media.removeEventListener("change", onChange);
  }, [theme]);

  return (
    <button
      type="button"
      onClick={() => {
        const next = nextTheme(theme);
        saveTheme(next);
        setTheme(next);
      }}
      className="rounded-lg border border-slate-300 px-3 py-2 text-sm hover:bg-slate-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-sky-500 dark:border-slate-700 dark:hover:bg-slate-800"
    >
      {THEME_LABEL[theme]}
    </button>
  );
}

function navClass({ isActive }: { isActive: boolean }) {
  return `whitespace-nowrap rounded-lg px-3 py-2 text-sm ${
    isActive
      ? "bg-slate-200 font-medium dark:bg-slate-800"
      : "hover:bg-slate-100 dark:hover:bg-slate-900"
  }`;
}

function subClass({ isActive }: { isActive: boolean }) {
  return `whitespace-nowrap border-b-2 px-3 py-2 text-sm ${
    isActive
      ? "border-sky-600 font-medium text-sky-800 dark:text-sky-300"
      : "border-transparent text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100"
  }`;
}

type Item = { to: string; label: string; end?: boolean; admin?: boolean; also?: string[] };
type Section = { label: string; to: string; match: string[]; items: Item[] };

/** Menü in fünf Bereichen; die Unterpunkte erscheinen als zweite Zeile. */
export const SECTIONS: Section[] = [
  { label: "Übersicht", to: "/", match: ["/"], items: [] },
  {
    label: "Inventar",
    to: "/assets",
    match: ["/assets", "/netze", "/topologie", "/dienste", "/zugaenge", "/standorte"],
    items: [
      { to: "/assets", label: "Assets" },
      { to: "/netze", label: "Netze" },
      { to: "/topologie", label: "Topologie" },
      { to: "/dienste", label: "Dienste" },
      { to: "/zugaenge", label: "Zugänge" },
      { to: "/standorte", label: "Standorte" },
    ],
  },
  {
    label: "Dokumentation",
    to: "/doku",
    match: ["/doku", "/vorlagen"],
    items: [
      { to: "/doku", label: "Einträge", also: ["/doku/"] },
      { to: "/vorlagen", label: "Vorlagen", admin: true },
    ],
  },
  {
    label: "Discovery",
    to: "/discovery",
    match: ["/discovery", "/clients", "/scan", "/ssh", "/snmp"],
    items: [
      // SNMP und Netzwerkscan sind Quellen und liegen als Reiter unter „Quellen“
      { to: "/discovery", label: "Quellen", also: ["/discovery/neu", "/discovery/", "/snmp", "/scan"] },
      { to: "/discovery/freigabe", label: "Freigabe" },
      { to: "/clients", label: "Clients" },
      { to: "/ssh", label: "SSH" },
    ],
  },
  {
    label: "Verwaltung",
    to: "/system",
    match: ["/system", "/berichte", "/jobs", "/benutzer", "/audit"],
    items: [
      { to: "/system", label: "System" },
      { to: "/berichte", label: "Berichte" },
      { to: "/jobs", label: "Jobs" },
      { to: "/benutzer", label: "Benutzer", admin: true },
      { to: "/audit", label: "Audit-Log", admin: true },
    ],
  },
];

/** Ist ein Unterpunkt aktiv? „also“ ergänzt weitere Pfade (z. B. Reiter unter „Quellen“). */
export function itemActive(item: Item, pathname: string): boolean {
  if (pathname === item.to) return true;
  if (item.to === "/discovery" && pathname.startsWith("/discovery/freigabe")) return false;
  return (item.also ?? []).some((p) => (p.endsWith("/") ? pathname.startsWith(p) : pathname === p || pathname.startsWith(`${p}/`)))
    || (!item.also && !item.end && pathname.startsWith(`${item.to}/`));
}

export function sectionFor(pathname: string): Section | null {
  const matches = SECTIONS.filter((s) =>
    s.match.some((m) => (m === "/" ? pathname === "/" : pathname === m || pathname.startsWith(`${m}/`))),
  );
  // Seiten ohne Bereich (z. B. „Mein Konto“) markieren keinen Menüpunkt
  return matches[matches.length - 1] ?? null;
}

export default function Layout() {
  const { me, logout } = useAuth();
  const navigate = useNavigate();
  const isAdmin = me?.role === "admin";
  const { pathname } = useLocation();
  const current = sectionFor(pathname);

  return (
    <div className="mx-auto flex min-h-screen max-w-5xl flex-col px-4 pb-10">
      <header className="flex flex-wrap items-center justify-between gap-3 py-4">
        <Logo />
        <GlobalSearch />
        <div className="flex items-center gap-2">
          {me && (
            <span className="hidden text-sm text-slate-600 sm:inline dark:text-slate-400">
              {me.display_name} · {ROLE_LABEL[me.role]}
            </span>
          )}
          <NavLink to="/konto" className={navClass}>
            Mein Konto
          </NavLink>
          <ThemeToggle />
          <button
            type="button"
            onClick={async () => {
              await logout();
              navigate("/login", { replace: true });
            }}
            className="rounded-lg px-3 py-2 text-sm hover:bg-slate-100 dark:hover:bg-slate-800"
          >
            Abmelden
          </button>
        </div>
      </header>
      <nav aria-label="Hauptnavigation" className="-mx-1 flex gap-1 overflow-x-auto pb-1">
        {SECTIONS.map((section) => (
          <NavLink
            key={section.label}
            to={section.to}
            end={section.to === "/"}
            className={() => navClass({ isActive: current?.label === section.label })}
          >
            {section.label}
          </NavLink>
        ))}
      </nav>
      {current && current.items.length > 0 && (
        <nav aria-label={`${current.label}: Unterpunkte`} className="-mx-1 mb-6 flex gap-1 overflow-x-auto border-b border-slate-200 dark:border-slate-800">
          {current.items
            .filter((item) => !item.admin || isAdmin)
            .map((item) => (
              <NavLink key={item.to} to={item.to} className={() => subClass({ isActive: itemActive(item, pathname) })}>
                {item.label}
              </NavLink>
            ))}
        </nav>
      )}
      {(!current || current.items.length === 0) && <div className="mb-6" />}
      <main className="flex flex-1 flex-col gap-6">
        <Outlet />
      </main>
      <footer className="mt-10 flex flex-wrap items-center justify-between gap-2 border-t border-slate-200 pt-4 text-xs text-slate-500 dark:border-slate-800 dark:text-slate-400">
        <span className="flex items-center gap-2">
          <LogoMark className="h-4 w-4" title="" />
          Nexora · Homelab-Dokumentation
        </span>
        <span>Version {__APP_VERSION__}</span>
      </footer>
    </div>
  );
}
