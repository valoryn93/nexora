import SourceTabs from "../components/SourceTabs";
/** SNMP: Profile, Gerät hinzufügen, Vorschläge aus LLDP, Geräte mit Mehrfachauswahl. */
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { Link, useNavigate } from "react-router";
import { api, errorMessage } from "../api/client";
import { ASSET_TYPE_LABEL, type AssetType } from "../api/inventory";
import { SNMP_STATUS_LABEL, snmpTone, type SnmpProbe, type SnmpProfile, type SnmpTarget, type Suggestion } from "../api/netdev";
import { useAuth } from "../auth/AuthContext";
import { Alert, Badge, Button, Card, DetailRow, Field, Select, formatDateTime } from "../components/ui";
import { confirmDialog } from "../components/confirm";

type ProfileForm = {
  name: string;
  snmp_version: "1" | "2c" | "3";
  community: string;
  username: string;
  auth_protocol: string;
  auth_key: string;
  priv_protocol: string;
  priv_key: string;
};

const EMPTY_PROFILE: ProfileForm = {
  name: "",
  snmp_version: "3",
  community: "",
  username: "",
  // SHA-1/AES-128 beherrschen fast alle Geräte; stärkere Verfahren wählen, wo möglich
  auth_protocol: "SHA",
  auth_key: "",
  priv_protocol: "AES",
  priv_key: "",
};

function profilePayload(f: ProfileForm, editing: boolean): Record<string, unknown> {
  const body: Record<string, unknown> = { name: f.name.trim(), snmp_version: f.snmp_version };
  const secret = (key: "community" | "auth_key" | "priv_key") => {
    if (f[key] || !editing) body[key] = f[key] || null;
  };
  if (f.snmp_version !== "3") {
    secret("community");
  } else {
    body.username = f.username.trim();
    body.auth_protocol = f.auth_protocol || null;
    body.priv_protocol = f.priv_protocol || null;
    secret("auth_key");
    if (f.priv_protocol) secret("priv_key");
  }
  return body;
}

function ProfilesCard({ admin }: { admin: boolean }) {
  const queryClient = useQueryClient();
  const profiles = useQuery({ queryKey: ["snmp", "profiles"], queryFn: () => api.get<SnmpProfile[]>("/snmp/profiles") });
  const [form, setForm] = useState<ProfileForm | null>(null);
  const [editing, setEditing] = useState<SnmpProfile | null>(null);
  const [error, setError] = useState<string | null>(null);
  const set = <K extends keyof ProfileForm>(key: K, value: ProfileForm[K]) => setForm((f) => (f ? { ...f, [key]: value } : f));

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (!form) return;
    setError(null);
    try {
      if (editing) {
        await api.patch(`/snmp/profiles/${editing.id}`, profilePayload(form, true), { headers: { "If-Match": `"${editing.version}"` } });
      } else {
        await api.post("/snmp/profiles", profilePayload(form, false));
      }
      setForm(null);
      setEditing(null);
      await queryClient.invalidateQueries({ queryKey: ["snmp"] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  const remove = async (p: SnmpProfile) => {
    if (!(await confirmDialog({ title: `Profil „${p.name}“ löschen?`, confirmLabel: "Löschen", danger: true }))) return;
    setError(null);
    try {
      await api.delete(`/snmp/profiles/${p.id}`);
      await queryClient.invalidateQueries({ queryKey: ["snmp"] });
    } catch (err) {
      setError(errorMessage(err));
    }
  };

  return (
    <Card
      title="SNMP-Profile"
      actions={admin && !form ? <Button variant="secondary" onClick={() => { setEditing(null); setForm(EMPTY_PROFILE); }}>Profil anlegen</Button> : undefined}
    >
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      {profiles.data?.length === 0 && !form && <p className="text-sm text-slate-600 dark:text-slate-400">Noch kein Profil. Empfohlen ist SNMP v3 mit Authentifizierung und Verschlüsselung, sofern das Gerät es kann.</p>}
      <p className="mb-3 text-xs text-slate-600 dark:text-slate-400">
        Version und Verfahren müssen exakt zu den SNMP-Einstellungen des Geräts passen – sonst antwortet es nicht. Im Nexora-LXC prüfst
        du ein Gerät mit <code>sudo nexora-manage snmp-test &lt;IP&gt; --community &lt;Wert&gt;</code> (testet v1 und v2c) oder
        <code> --profile &lt;Name&gt;</code>.
      </p>
      <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
        {profiles.data?.map((p) => (
          <li key={p.id} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span>
              <span className="font-medium">{p.name}</span>
              <span className="ml-2 text-slate-600 dark:text-slate-400">
                {p.snmp_version !== "3" ? `v${p.snmp_version} (Community)` : `v3 · ${p.username} · ${p.auth_protocol ?? "ohne Auth"} / ${p.priv_protocol ?? "ohne Verschlüsselung"}`}
                {` · ${p.used_by} Gerät(e)`}
              </span>
              {p.snmp_version !== "3" && <span className="ml-2"><Badge tone="warn">unverschlüsselt</Badge></span>}
            </span>
            {admin && (
              <span className="flex gap-1">
                <Button variant="ghost" size="sm" onClick={() => { setEditing(p); setForm({ ...EMPTY_PROFILE, name: p.name, snmp_version: p.snmp_version, username: p.username ?? "", auth_protocol: p.auth_protocol ?? "", priv_protocol: p.priv_protocol ?? "" }); }}>Bearbeiten</Button>
                <Button variant="ghost" size="sm" onClick={() => remove(p)}>Löschen</Button>
              </span>
            )}
          </li>
        ))}
      </ul>
      {form && (
        <form onSubmit={save} className="mt-4 grid gap-3 sm:grid-cols-2 items-end" aria-label="SNMP-Profil">
          <Field label="Name" required value={form.name} onChange={(e) => set("name", e.target.value)} />
          <Select label="Version" value={form.snmp_version} onChange={(e) => set("snmp_version", e.target.value as "1" | "2c" | "3")}>
            <option value="3">SNMP v3 (empfohlen, wenn das Gerät es kann)</option>
            <option value="2c">SNMP v2c</option>
            <option value="1">SNMP v1 (ältere Geräte, viele Drucker)</option>
          </Select>
          {form.snmp_version !== "3" ? (
            <Field label="Community" type="password" autoComplete="off" value={form.community} onChange={(e) => set("community", e.target.value)} hint={editing ? "Leer lassen = unverändert" : "Wird unverschlüsselt übertragen."} />
          ) : (
            <>
              <Field label="Benutzer" value={form.username} onChange={(e) => set("username", e.target.value)} autoComplete="off" />
              <Select label="Authentifizierung" value={form.auth_protocol} onChange={(e) => set("auth_protocol", e.target.value)}>
                <option value="SHA">SHA-1 (von fast allen Geräten unterstützt)</option>
                <option value="SHA-256">SHA-256</option>
                <option value="SHA-512">SHA-512</option>
                <option value="MD5">MD5 (veraltet)</option>
              </Select>
              <Field label="Auth-Schlüssel" type="password" autoComplete="new-password" value={form.auth_key} onChange={(e) => set("auth_key", e.target.value)} hint={editing ? "Leer lassen = unverändert" : "Mindestens 8 Zeichen"} />
              <Select label="Verschlüsselung" value={form.priv_protocol} onChange={(e) => set("priv_protocol", e.target.value)}>
                <option value="AES">AES-128</option>
                <option value="AES-256">AES-256</option>
                <option value="DES">DES (veraltet)</option>
                <option value="">keine</option>
              </Select>
              {form.priv_protocol && (
                <Field label="Privacy-Schlüssel" type="password" autoComplete="new-password" value={form.priv_key} onChange={(e) => set("priv_key", e.target.value)} hint={editing ? "Leer lassen = unverändert" : "Mindestens 8 Zeichen"} />
              )}
            </>
          )}
          <div className="flex items-end gap-2 sm:col-span-2">
            <Button type="submit">{editing ? "Speichern" : "Anlegen"}</Button>
            <Button variant="secondary" onClick={() => { setForm(null); setEditing(null); }}>Abbrechen</Button>
          </div>
        </form>
      )}
    </Card>
  );
}

function AddDeviceCard({ profiles, preset, onDone }: { profiles: SnmpProfile[]; preset: { address: string; name: string } | null; onDone: () => void }) {
  const navigate = useNavigate();
  const [address, setAddress] = useState(preset?.address ?? "");
  const [port, setPort] = useState("161");
  const [profileId, setProfileId] = useState(profiles[0]?.id ?? "");
  const [probe, setProbe] = useState<SnmpProbe | null>(null);
  const [name, setName] = useState(preset?.name ?? "");
  const [type, setType] = useState<AssetType>("switch");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const runProbe = async () => {
    setError(null);
    setBusy(true);
    try {
      const result = await api.post<SnmpProbe>("/snmp/probe", { address: address.trim(), port: Number(port), profile_id: profileId });
      setProbe(result);
      if (!name && result.sys_name) setName(result.sys_name);
      setType(result.suggested_type);
    } catch (err) {
      setProbe(null);
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  const add = async () => {
    setError(null);
    setBusy(true);
    try {
      const asset = await api.post<{ id: string }>("/snmp/devices", { address: address.trim(), port: Number(port), profile_id: profileId, name: name.trim(), asset_type: type });
      onDone();
      navigate(`/assets/${asset.id}`);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  if (profiles.length === 0) return <Card title="Gerät hinzufügen"><p className="text-sm">Zuerst ein SNMP-Profil anlegen.</p></Card>;
  return (
    <Card title="Gerät hinzufügen">
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      <div className="grid gap-3 sm:grid-cols-3 items-end">
        <Field label="IP-Adresse" value={address} onChange={(e) => { setAddress(e.target.value); setProbe(null); }} />
        <Field label="Port" type="number" min={1} max={65535} value={port} onChange={(e) => setPort(e.target.value)} />
        <Select label="Profil" value={profileId} onChange={(e) => { setProfileId(e.target.value); setProbe(null); }}>
          {profiles.map((p) => (
            <option key={p.id} value={p.id}>{p.name}</option>
          ))}
        </Select>
      </div>
      <div className="mt-3"><Button variant="secondary" disabled={busy || !address.trim()} onClick={runProbe}>Abfragen</Button></div>
      {probe && (
        <div className="mt-4 flex flex-col gap-3">
          <dl className="divide-y divide-slate-200 dark:divide-slate-800">
            <DetailRow label="Name (sysName)">{probe.sys_name ?? "–"}</DetailRow>
            <DetailRow label="Beschreibung">{probe.sys_descr ?? "–"}</DetailRow>
          </dl>
          <div className="grid gap-3 sm:grid-cols-2 items-end">
            <Field label="Name des Assets" value={name} onChange={(e) => setName(e.target.value)} required />
            <Select label="Typ" value={type} onChange={(e) => setType(e.target.value as AssetType)}>
              {Object.entries(ASSET_TYPE_LABEL).map(([v, l]) => (
                <option key={v} value={v}>{l}</option>
              ))}
            </Select>
          </div>
          <div><Button disabled={busy || !name.trim()} onClick={add}>Hinzufügen und abfragen</Button></div>
        </div>
      )}
    </Card>
  );
}

export default function SnmpPage() {
  const { me } = useAuth();
  const admin = me?.role === "admin";
  const queryClient = useQueryClient();
  const profiles = useQuery({ queryKey: ["snmp", "profiles"], queryFn: () => api.get<SnmpProfile[]>("/snmp/profiles") });
  const targets = useQuery({ queryKey: ["snmp", "targets"], queryFn: () => api.get<SnmpTarget[]>("/snmp/targets"), refetchInterval: 15_000 });
  const suggestions = useQuery({ queryKey: ["snmp", "suggestions"], queryFn: () => api.get<Suggestion[]>("/snmp/suggestions") });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [profileId, setProfileId] = useState("");
  const [preset, setPreset] = useState<{ address: string; name: string } | null>(null);
  const [message, setMessage] = useState<{ kind: "error" | "success"; text: string } | null>(null);

  const items = targets.data ?? [];
  const chosen = items.filter((t) => selected.has(t.asset.id));
  const toggle = (id: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const act = async (action: () => Promise<string>) => {
    setMessage(null);
    try {
      const text = await action();
      setMessage({ kind: "success", text });
      setSelected(new Set());
      await queryClient.invalidateQueries({ queryKey: ["snmp"] });
    } catch (err) {
      setMessage({ kind: "error", text: errorMessage(err) });
    }
  };

  const profileList = profiles.data ?? [];
  const chosenProfile = profileId || profileList[0]?.id || "";

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Quellen</h1>
      <SourceTabs />
      {message && <Alert kind={message.kind}>{message.text}</Alert>}
      <ProfilesCard admin={admin} />
      {admin && profiles.data && (
        <AddDeviceCard
          key={preset?.address ?? "neu"}
          profiles={profileList}
          preset={preset}
          onDone={() => void queryClient.invalidateQueries({ queryKey: ["snmp"] })}
        />
      )}
      {(suggestions.data?.length ?? 0) > 0 && (
        <Card title="Per LLDP entdeckt">
          <ul className="divide-y divide-slate-200 text-sm dark:divide-slate-800">
            {suggestions.data?.map((s) => (
              <li key={s.address} className="flex flex-wrap items-center justify-between gap-2 py-2">
                <span>
                  <span className="font-medium">{s.name ?? s.address}</span>
                  <span className="ml-2 font-mono">{s.address}</span>
                  <span className="ml-2 text-slate-600 dark:text-slate-400">
                    an {s.seen_at.map((p) => `${p.asset_name} ${p.port}`).join(", ")}
                  </span>
                </span>
                {admin && <Button variant="secondary" size="sm" onClick={() => setPreset({ address: s.address, name: s.name ?? "" })}>Hinzufügen</Button>}
              </li>
            ))}
          </ul>
        </Card>
      )}
      <Card title="Geräte">
        {targets.error && <Alert>{errorMessage(targets.error)}</Alert>}
        {admin && items.length > 0 && (
          <div className="mb-3 flex flex-wrap items-end gap-2">
            <Button variant="secondary" onClick={() => setSelected(chosen.length === items.length ? new Set() : new Set(items.map((t) => t.asset.id)))}>
              {chosen.length === items.length ? "Auswahl aufheben" : "Alle auswählen"}
            </Button>
            <Select label="Profil" value={chosenProfile} onChange={(e) => setProfileId(e.target.value)}>
              {profileList.map((p) => (
                <option key={p.id} value={p.id}>{p.name}</option>
              ))}
            </Select>
            <Button
              disabled={!chosen.length || !chosenProfile}
              onClick={() =>
                act(async () => {
                  await api.post("/snmp/targets/enable", { asset_ids: chosen.map((t) => t.asset.id), enabled: true, profile_id: chosenProfile });
                  return `${chosen.length} Gerät(e) eingeschaltet.`;
                })
              }
            >
              Einschalten ({chosen.length})
            </Button>
            <Button
              variant="ghost"
              disabled={!chosen.length}
              onClick={() =>
                act(async () => {
                  await api.post("/snmp/targets/enable", { asset_ids: chosen.map((t) => t.asset.id), enabled: false });
                  return `${chosen.length} Gerät(e) ausgeschaltet.`;
                })
              }
            >
              Ausschalten
            </Button>
            <Button
              variant="secondary"
              onClick={() =>
                act(async () => {
                  const { enqueued } = await api.post<{ enqueued: number }>("/snmp/run-all");
                  return `${enqueued} Abfrage(n) eingereiht.`;
                })
              }
            >
              Alle eingeschalteten abfragen
            </Button>
          </div>
        )}
        {items.length === 0 && <p className="text-sm text-slate-600 dark:text-slate-400">Keine passenden Assets.</p>}
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {items.map((t) => (
            <li key={t.asset.id} className="flex flex-col gap-1 py-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-3">
                  {admin && <input type="checkbox" className="h-5 w-5" aria-label={`${t.asset.name} auswählen`} checked={selected.has(t.asset.id)} onChange={() => toggle(t.asset.id)} />}
                  <Link to={`/assets/${t.asset.id}`} className="font-medium text-sky-700 underline dark:text-sky-400">{t.asset.name}</Link>
                  <span className="text-xs text-slate-600 dark:text-slate-400">{ASSET_TYPE_LABEL[t.asset.asset_type]}</span>
                </div>
                {!t.enabled ? <Badge>Aus</Badge> : <Badge tone={snmpTone(t.last_status)}>{t.last_status ? SNMP_STATUS_LABEL[t.last_status] : "Noch nicht abgefragt"}</Badge>}
              </div>
              <p className="text-sm text-slate-600 dark:text-slate-400">
                {t.effective_address ? `${t.effective_address}:${t.port}` : "keine Adresse"}
                {t.profile_id && ` · ${profileList.find((p) => p.id === t.profile_id)?.name ?? ""}`}
                {t.last_run_at && ` · ${formatDateTime(t.last_run_at)}`}
              </p>
              {t.enabled && t.last_message && <p className="text-sm">{t.last_message}</p>}
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}
