import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { api, errorMessage } from "../api/client";
import {
  ROLE_LABEL,
  type CreatedUser,
  type Role,
  type TemporaryPassword,
  type User,
} from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { Alert, Button, Card, Field, SecretBox, formatDateTime } from "../components/ui";
import { confirmDialog } from "../components/confirm";

const USERS_KEY = ["users"] as const;

function RoleSelect({ value, onChange }: { value: Role; onChange: (role: Role) => void }) {
  return (
    <label className="flex flex-col gap-1 text-sm font-medium">
      Rolle
      <select
        value={value}
        onChange={(e) => onChange(e.target.value as Role)}
        className="h-10 rounded-lg border border-slate-300 bg-white px-3 text-sm font-normal dark:border-slate-700 dark:bg-slate-900"
      >
        <option value="readonly">{ROLE_LABEL.readonly}</option>
        <option value="admin">{ROLE_LABEL.admin}</option>
      </select>
    </label>
  );
}

function CreateUserForm({ onCreated }: { onCreated: (result: CreatedUser) => void }) {
  const [username, setUsername] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [role, setRole] = useState<Role>("readonly");
  const [reveal, setReveal] = useState(false);
  const create = useMutation({
    mutationFn: () =>
      api.post<CreatedUser>("/users", { username, display_name: displayName, role, can_reveal_secrets: reveal }),
    onSuccess: (result) => {
      setUsername("");
      setDisplayName("");
      setRole("readonly");
      setReveal(false);
      onCreated(result);
    },
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    create.mutate();
  };

  return (
    <form onSubmit={submit} className="grid gap-4 sm:grid-cols-4 sm:items-end" aria-label="Benutzer anlegen">
      <Field
        label="Benutzername"
        required
        autoCapitalize="none"
        pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]{1,62}"
        value={username}
        onChange={(e) => setUsername(e.target.value)}
      />
      <Field
        label="Anzeigename"
        required
        maxLength={100}
        value={displayName}
        onChange={(e) => setDisplayName(e.target.value)}
      />
      <RoleSelect value={role} onChange={setRole} />
      <Button type="submit" disabled={create.isPending}>
        Anlegen
      </Button>
      <label className="flex items-center gap-2 text-sm sm:col-span-4">
        <input type="checkbox" className="h-4 w-4" checked={reveal} onChange={(e) => setReveal(e.target.checked)} />
        Darf Passwörter aus den Zugängen abrufen (in die Zwischenablage kopieren)
      </label>
      {create.error && (
        <div className="sm:col-span-4">
          <Alert>{errorMessage(create.error)}</Alert>
        </div>
      )}
    </form>
  );
}

function RenameForm({ user, onSave, onCancel }: { user: User; onSave: (changes: { username?: string; display_name?: string }) => Promise<void>; onCancel: () => void }) {
  const [username, setUsername] = useState(user.username);
  const [displayName, setDisplayName] = useState(user.display_name);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const changes: { username?: string; display_name?: string } = {};
    if (username.trim().toLowerCase() !== user.username) changes.username = username.trim();
    if (displayName.trim() !== user.display_name) changes.display_name = displayName.trim();
    if (Object.keys(changes).length === 0) {
      onCancel();
      return;
    }
    await onSave(changes);
  };
  return (
    <form onSubmit={submit} className="grid gap-3 sm:grid-cols-[1fr_1fr_auto] sm:items-end" aria-label={`Namen von ${user.username} ändern`}>
      <Field
        label="Benutzername"
        required
        autoCapitalize="none"
        pattern="[a-zA-Z0-9][a-zA-Z0-9._\-]{1,62}"
        hint="Name für die Anmeldung"
        value={username}
        onChange={(e) => setUsername(e.target.value)}
      />
      <Field label="Anzeigename" required maxLength={100} value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
      <div className="flex gap-2">
        <Button type="submit">Speichern</Button>
        <Button variant="secondary" onClick={onCancel}>Abbrechen</Button>
      </div>
    </form>
  );
}

function UserRow({ user, self, onSecret }: { user: User; self: boolean; onSecret: (text: string, value: string) => void }) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [renaming, setRenaming] = useState(false);
  const { refresh: refreshMe } = useAuth();
  const refresh = () => queryClient.invalidateQueries({ queryKey: USERS_KEY });

  const run = async (action: () => Promise<void>): Promise<boolean> => {
    setError(null);
    try {
      await action();
      await refresh();
      return true;
    } catch (err) {
      setError(errorMessage(err));
      await refresh();
      return false;
    }
  };

  const patch = (changes: Partial<Pick<User, "role" | "is_active" | "can_reveal_secrets" | "username" | "display_name">>) =>
    run(async () => {
      await api.patch(`/users/${user.id}`, changes, { headers: { "If-Match": `"${user.version}"` } });
    });

  return (
    <li className="flex flex-col gap-2 py-4">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div>
          <p className="font-medium">
            {user.display_name} <span className="text-sm text-slate-500">({user.username})</span>
          </p>
          <p className="text-sm text-slate-600 dark:text-slate-400">
            {ROLE_LABEL[user.role]}
            {!user.is_active && " · deaktiviert"}
            {user.locked && " · gesperrt"}
            {user.totp_enabled && " · 2FA aktiv"}
            {user.can_reveal_secrets && " · darf Passwörter abrufen"}
            {user.must_change_password && " · Startpasswort"} · Letzte Anmeldung:{" "}
            {formatDateTime(user.last_login_at)}
          </p>
        </div>
      </div>
      {error && <Alert>{error}</Alert>}
      {renaming && (
        <RenameForm
          user={user}
          onCancel={() => setRenaming(false)}
          onSave={async (changes) => {
            // Bei einem Fehler (z. B. Name vergeben) bleibt das Formular offen.
            if (await patch(changes)) {
              if (self) await refreshMe();
              setRenaming(false);
            }
          }}
        />
      )}
      <div className="flex flex-wrap gap-2">
        {!renaming && (
          <Button variant="secondary" onClick={() => { setError(null); setRenaming(true); }}>
            Namen ändern
          </Button>
        )}
        <Button
          variant="secondary"
          onClick={() => patch({ role: user.role === "admin" ? "readonly" : "admin" })}
        >
          {user.role === "admin" ? "Zu „Nur lesen“" : "Zum Administrator"}
        </Button>
        <Button variant="secondary" onClick={() => patch({ can_reveal_secrets: !user.can_reveal_secrets })}>
          {user.can_reveal_secrets ? "Passwortabruf entziehen" : "Passwortabruf erlauben"}
        </Button>
        {!self && (
          <Button variant="secondary" onClick={() => patch({ is_active: !user.is_active })}>
            {user.is_active ? "Deaktivieren" : "Aktivieren"}
          </Button>
        )}
        <Button
          variant="secondary"
          onClick={async () => {
            if (!(await confirmDialog({ title: `Neues Startpasswort für ${user.username}?`, message: "Alle Sitzungen des Benutzers werden beendet.", confirmLabel: "Startpasswort erzeugen" }))) return;
            void run(async () => {
              const result = await api.post<TemporaryPassword>(`/users/${user.id}/reset-password`);
              onSecret(`Startpasswort für ${user.username}`, result.temporary_password);
            });
          }}
        >
          Passwort zurücksetzen
        </Button>
        {user.totp_enabled && (
          <Button
            variant="secondary"
            onClick={async () => {
              if (!(await confirmDialog({ title: `Zwei-Faktor-Anmeldung für ${user.username} zurücksetzen?`, confirmLabel: "Zurücksetzen", danger: true }))) return;
              void run(async () => {
                await api.post(`/users/${user.id}/reset-totp`);
              });
            }}
          >
            2FA zurücksetzen
          </Button>
        )}
        {!self && (
          <Button
            variant="danger"
            onClick={async () => {
              if (!(await confirmDialog({ title: `Benutzer ${user.username} löschen?`, message: "Das lässt sich nicht rückgängig machen.", confirmLabel: "Endgültig löschen", danger: true }))) return;
              void run(async () => {
                await api.delete(`/users/${user.id}`);
              });
            }}
          >
            Löschen
          </Button>
        )}
      </div>
    </li>
  );
}

export default function UsersPage() {
  const { me } = useAuth();
  const queryClient = useQueryClient();
  const [secret, setSecret] = useState<{ label: string; value: string } | null>(null);
  const users = useQuery({ queryKey: USERS_KEY, queryFn: () => api.get<User[]>("/users") });

  return (
    <>
      <h1 className="text-2xl font-semibold tracking-tight">Benutzer</h1>
      {secret && <SecretBox label={secret.label} value={secret.value} />}
      <Card title="Neuer Benutzer">
        <CreateUserForm
          onCreated={(result) => {
            setSecret({
              label: `Startpasswort für ${result.user.username}`,
              value: result.temporary_password,
            });
            void queryClient.invalidateQueries({ queryKey: USERS_KEY });
          }}
        />
      </Card>
      <Card title="Alle Benutzer">
        {users.error && <Alert>{errorMessage(users.error)}</Alert>}
        <ul className="divide-y divide-slate-200 dark:divide-slate-800">
          {users.data?.map((u) => (
            <UserRow
              key={u.id}
              user={u}
              self={u.id === me?.id}
              onSecret={(label, value) => setSecret({ label, value })}
            />
          ))}
        </ul>
      </Card>
    </>
  );
}
