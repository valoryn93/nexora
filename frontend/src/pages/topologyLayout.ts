/**
 * Feste Anordnung der Topologie (ähnlich UniFi):
 *   Ebene 0: Router/Firewalls · Ebene 1: Switches/Access Points · Ebene 2: übrige Geräte
 *   Gäste (VMs, LXC) stehen untereinander unter ihrem Host bzw. ihrer Anbindung, eingerückt.
 *   Verschachtelte Gäste (z. B. LXC hinter einer OPNsense-VM) bilden einen Baum: Gäste ohne
 *   eigene Kinder stehen oben, Gäste mit Kindern darunter. So läuft keine Linie durch
 *   einen fremden Knoten.
 * Reine Funktion ohne DOM, damit sie testbar bleibt.
 */
export type LayoutNode = { id: string; kind: "asset" | "network"; asset_type: string; label: string };
export type LayoutEdge = { source: string; target: string; kind: string };
export type Position = { x: number; y: number };

export const COLUMN = 220;
export const LEVEL = 170;
export const GUEST_ROW = 46;
export const GUEST_INDENT = 34;

const LEVEL_OF: Record<string, number> = { router: 0, firewall: 0, switch: 1, access_point: 1 };

export function computeLayout(nodes: LayoutNode[], edges: LayoutEdge[]): Record<string, Position> {
  const ids = new Set(nodes.map((n) => n.id));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const guestsOf = new Map<string, string[]>();
  const hostOf = new Map<string, string>();
  for (const e of edges) {
    if (e.kind === "host" && ids.has(e.source) && ids.has(e.target) && !hostOf.has(e.target)) {
      hostOf.set(e.target, e.source);
      guestsOf.set(e.source, [...(guestsOf.get(e.source) ?? []), e.target]);
    }
  }
  // Uplink eines Geräts: „Verbunden mit“, sonst erster Nachbar einer höheren Ebene über
  // LLDP, MAC-Tabelle oder manuell
  const level = (id: string) => {
    const n = byId.get(id);
    return n?.kind === "network" ? -1 : (LEVEL_OF[n?.asset_type ?? ""] ?? 2);
  };
  const uplink = new Map<string, string>();
  for (const e of edges) {
    if (e.kind === "connected" && ids.has(e.source) && ids.has(e.target) && !hostOf.has(e.target) && !uplink.has(e.target)) {
      uplink.set(e.target, e.source);
    }
  }
  for (const e of edges) {
    if (e.kind === "host" || e.kind === "connected" || e.kind === "network" || !ids.has(e.source) || !ids.has(e.target)) continue;
    for (const [a, b] of [[e.source, e.target], [e.target, e.source]] as const) {
      if (!hostOf.has(a) && level(b) < level(a) && level(b) >= 0 && !uplink.has(a)) uplink.set(a, b);
    }
  }
  const name = (id: string) => byId.get(id)?.label.toLowerCase() ?? id;
  const positions: Record<string, Position> = {};

  // Ebene 2 (ohne Gäste): nach Uplink gruppiert, damit Geräte unter ihrem Switch stehen
  const bottom = nodes
    .filter((n) => n.kind === "asset" && level(n.id) === 2 && !hostOf.has(n.id))
    .map((n) => n.id)
    .sort((a, b) => (uplink.get(a) ?? "~").localeCompare(uplink.get(b) ?? "~") || name(a).localeCompare(name(b)));
  bottom.forEach((id, i) => {
    positions[id] = { x: i * COLUMN, y: 2 * LEVEL };
  });
  // Ebenen 1 und 0: über der Mitte ihrer Kinder, sonst rechts angehängt
  let free = bottom.length;
  for (const lvl of [1, 0]) {
    const members = nodes.filter((n) => n.kind === "asset" && level(n.id) === lvl && !hostOf.has(n.id)).map((n) => n.id);
    const placedX: number[] = [];
    for (const id of members.sort((a, b) => name(a).localeCompare(name(b)))) {
      const children = Object.keys(positions).filter((c) => uplink.get(c) === id);
      let x = children.length
        ? children.reduce((sum, c) => sum + (positions[c]?.x ?? 0), 0) / children.length
        : free++ * COLUMN;
      while (placedX.some((px) => Math.abs(px - x) < COLUMN * 0.8)) x += COLUMN;
      placedX.push(x);
      positions[id] = { x, y: lvl * LEVEL };
    }
  }
  // Gäste als Baum unter ihrem Host: erst die ohne eigene Kinder, dann die mit Kindern
  const hasGuests = (id: string) => (guestsOf.get(id)?.length ?? 0) > 0;
  const placeGuests = (host: string, depth: number, firstY: number, seen: Set<string>): number => {
    const origin = positions[host];
    let y = firstY;
    if (!origin) return y;
    const ordered = [...(guestsOf.get(host) ?? [])]
      .filter((g) => !seen.has(g))
      .sort((a, b) => Number(hasGuests(a)) - Number(hasGuests(b)) || name(a).localeCompare(name(b)));
    for (const guest of ordered) {
      seen.add(guest);
      positions[guest] = { x: origin.x + GUEST_INDENT, y };
      y += GUEST_ROW;
      if (hasGuests(guest) && depth < 32) y = placeGuests(guest, depth + 1, y, seen);
    }
    return y;
  };
  const seen = new Set<string>();
  for (const host of guestsOf.keys()) {
    // Wurzeln sind Hosts, die selbst kein Gast sind; verschachtelte folgen rekursiv
    const origin = positions[host];
    if (hostOf.has(host) || !origin) continue;
    placeGuests(host, 0, origin.y + 84, seen);
  }
  // Netze oben als eigene Reihe; verwaiste Knoten (z. B. Gäste eines ausgefilterten Hosts) rechts
  nodes
    .filter((n) => n.kind === "network")
    .forEach((n, i) => {
      positions[n.id] = { x: i * COLUMN, y: -LEVEL };
    });
  for (const n of nodes) {
    if (!positions[n.id]) positions[n.id] = { x: free++ * COLUMN, y: 2 * LEVEL };
  }
  return positions;
}
