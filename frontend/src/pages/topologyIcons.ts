/** Schlichte Linien-Symbole je Gerätetyp (SVG als data:-URI, von der CSP erlaubt). */
const PATHS: Record<string, string> = {
  // Server/Host: drei Einschübe
  server: '<rect x="5" y="5" width="22" height="6" rx="1.5"/><rect x="5" y="13" width="22" height="6" rx="1.5"/><rect x="5" y="21" width="22" height="6" rx="1.5"/><path d="M9 8h.01M9 16h.01M9 24h.01" stroke-width="2.6"/>',
  // Container: Würfel
  container: '<path d="M16 4l11 6v12l-11 6-11-6V10z"/><path d="M5 10l11 6 11-6M16 16v12"/>',
  // VM: Fenster
  vm: '<rect x="4" y="6" width="24" height="18" rx="2"/><path d="M4 11h24M12 28h8M16 24v4"/>',
  // Switch: Gehäuse mit Ports
  switch: '<rect x="3" y="10" width="26" height="12" rx="2"/><path d="M8 16h.01M12 16h.01M16 16h.01M20 16h.01M24 16h.01" stroke-width="2.6"/>',
  // Router/Firewall: Schild
  shield: '<path d="M16 4l10 4v7c0 7-4.5 11-10 13C10.5 26 6 22 6 15V8z"/><path d="M12 16l3 3 5-6"/>',
  // Access Point: Funkwellen
  ap: '<circle cx="16" cy="22" r="2"/><path d="M10 16a8.5 8.5 0 0112 0M6 12a14 14 0 0120 0"/>',
  // Home Assistant: Haus
  home: '<path d="M5 15L16 5l11 10"/><path d="M8 13v14h16V13"/><path d="M14 27v-7h4v7"/>',
  // NAS/Speicher: Zylinder
  storage: '<ellipse cx="16" cy="8" rx="10" ry="3.5"/><path d="M6 8v16c0 2 4.5 3.5 10 3.5S26 26 26 24V8M6 16c0 2 4.5 3.5 10 3.5S26 18 26 16"/>',
  // Drucker
  printer: '<path d="M9 12V5h14v7"/><rect x="5" y="12" width="22" height="10" rx="2"/><path d="M9 19h14v8H9z"/>',
  // Client: Laptop
  laptop: '<rect x="7" y="7" width="18" height="13" rx="1.5"/><path d="M3 25h26"/>',
  // Netz: Wolke
  network: '<path d="M10 24h13a5 5 0 000-10 7 7 0 00-13.5-1.5A5.5 5.5 0 0010 24z"/>',
  // USV: Batterie mit Blitz
  battery: '<rect x="4" y="9" width="22" height="14" rx="2"/><path d="M26 13h2v6h-2"/><path d="M16 11l-4 6h5l-2 5"/>',
  // Sonstiges/IoT: Punkt mit Ring
  other: '<circle cx="16" cy="16" r="10"/><circle cx="16" cy="16" r="3"/>',
};

const BY_TYPE: Record<string, string> = {
  pve_node: "server",
  server: "server",
  pbs: "storage",
  nas: "storage",
  lxc: "container",
  vm: "vm",
  switch: "switch",
  router: "shield",
  firewall: "shield",
  access_point: "ap",
  home_assistant: "home",
  printer: "printer",
  client: "laptop",
  ups: "battery",
  network: "network",
};

export function iconFor(assetType: string, color: string): string {
  const body = PATHS[BY_TYPE[assetType] ?? "other"] ?? PATHS.other;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 32 32" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${body}</svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}
