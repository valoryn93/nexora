import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router";
import { ROLE_LABEL } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { applyTheme, loadTheme, nextTheme, saveTheme, type Theme } from "../theme";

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

type Item = { to: string; label: string; end?: boolean; admin?: boolean };
type Section = { label: string; to: string; match: string[]; items: Item[] };

/** Menü in vier Bereichen; die Unterpunkte erscheinen als zweite Zeile. */
export const SECTIONS: Section[] = [
  { label: "Übersicht", to: "/", match: ["/"], items: [] },
  {
    label: "Inventar",
    to: "/assets",
    match: ["/assets", "/netze", "/topologie", "/dienste", "/zugaenge"],
    items: [
      { to: "/assets", label: "Assets" },
      { to: "/netze", label: "Netze" },
      { to: "/topologie", label: "Topologie" },
      { to: "/dienste", label: "Dienste" },
      { to: "/zugaenge", label: "Zugänge" },
    ],
  },
  {
    label: "Discovery",
    to: "/discovery",
    match: ["/discovery", "/clients", "/scan", "/ssh", "/snmp"],
    items: [
      { to: "/discovery", label: "Quellen", end: true },
      { to: "/discovery/freigabe", label: "Freigabe" },
      { to: "/clients", label: "Clients" },
      { to: "/scan", label: "Scan" },
      { to: "/ssh", label: "SSH" },
      { to: "/snmp", label: "SNMP" },
    ],
  },
  {
    label: "Verwaltung",
    to: "/berichte",
    match: ["/berichte", "/jobs", "/benutzer", "/audit"],
    items: [
      { to: "/berichte", label: "Berichte" },
      { to: "/jobs", label: "Jobs" },
      { to: "/benutzer", label: "Benutzer", admin: true },
      { to: "/audit", label: "Audit-Log", admin: true },
    ],
  },
];

export function sectionFor(pathname: string): Section {
  const matches = SECTIONS.filter((s) =>
    s.match.some((m) => (m === "/" ? pathname === "/" : pathname === m || pathname.startsWith(`${m}/`))),
  );
  return matches[matches.length - 1] ?? (SECTIONS[0] as Section);
}

export default function Layout() {
  const { me, logout } = useAuth();
  const navigate = useNavigate();
  const isAdmin = me?.role === "admin";
  const current = sectionFor(useLocation().pathname);

  return (
    <div className="mx-auto flex min-h-screen max-w-5xl flex-col px-4 pb-10">
      <header className="flex flex-wrap items-center justify-between gap-3 py-4">
        <span className="text-xl font-semibold tracking-tight">Nexora</span>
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
            className={() => navClass({ isActive: current.label === section.label })}
          >
            {section.label}
          </NavLink>
        ))}
      </nav>
      {current.items.length > 0 && (
        <nav aria-label={`${current.label}: Unterpunkte`} className="-mx-1 mb-6 flex gap-1 overflow-x-auto border-b border-slate-200 dark:border-slate-800">
          {current.items
            .filter((item) => !item.admin || isAdmin)
            .map((item) => (
              <NavLink key={item.to} to={item.to} end={item.end ?? false} className={subClass}>
                {item.label}
              </NavLink>
            ))}
        </nav>
      )}
      {current.items.length === 0 && <div className="mb-6" />}
      <main className="flex flex-col gap-6">
        <Outlet />
      </main>
    </div>
  );
}
