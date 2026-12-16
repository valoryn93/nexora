import { useEffect, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router";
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

export default function Layout() {
  const { me, logout } = useAuth();
  const navigate = useNavigate();
  const isAdmin = me?.role === "admin";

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
      <nav aria-label="Hauptnavigation" className="-mx-1 mb-6 flex gap-1 overflow-x-auto pb-1">
        <NavLink to="/" end className={navClass}>
          Übersicht
        </NavLink>
        <NavLink to="/assets" className={navClass}>
          Assets
        </NavLink>
        <NavLink to="/netze" className={navClass}>
          Netze
        </NavLink>
        <NavLink to="/discovery" className={navClass}>
          Discovery
        </NavLink>
        <NavLink to="/ssh" className={navClass}>
          SSH
        </NavLink>
        <NavLink to="/snmp" className={navClass}>
          SNMP
        </NavLink>
        <NavLink to="/clients" className={navClass}>
          Clients
        </NavLink>
        <NavLink to="/jobs" className={navClass}>
          Jobs
        </NavLink>
        {isAdmin && (
          <>
            <NavLink to="/benutzer" className={navClass}>
              Benutzer
            </NavLink>
            <NavLink to="/audit" className={navClass}>
              Audit-Log
            </NavLink>
          </>
        )}
        <NavLink to="/konto" className={navClass}>
          Mein Konto
        </NavLink>
      </nav>
      <main className="flex flex-col gap-6">
        <Outlet />
      </main>
    </div>
  );
}
