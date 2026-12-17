/** Reiter unter Discovery › Quellen: API-Quellen, SNMP-Geräte und Netzwerkscan. */
import { NavLink } from "react-router";

const TABS = [
  { to: "/discovery", label: "API-Quellen", end: true },
  { to: "/snmp", label: "SNMP" },
  { to: "/scan", label: "Netzwerkscan" },
];

export default function SourceTabs() {
  return (
    <nav aria-label="Arten von Quellen" className="flex w-fit flex-wrap gap-1 rounded-lg bg-slate-100 p-1 dark:bg-slate-900">
      {TABS.map((tab) => (
        <NavLink
          key={tab.to}
          to={tab.to}
          end={tab.end ?? false}
          className={({ isActive }) =>
            `inline-flex h-8 items-center rounded-md px-3 text-sm ${
              isActive
                ? "bg-white font-medium shadow-sm dark:bg-slate-800"
                : "text-slate-600 hover:text-slate-900 dark:text-slate-400 dark:hover:text-slate-100"
            }`
          }
        >
          {tab.label}
        </NavLink>
      ))}
    </nav>
  );
}
