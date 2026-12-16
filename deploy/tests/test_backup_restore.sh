#!/usr/bin/env bash
# Ende-zu-Ende-Test für backup.sh und restore.sh gegen ein echtes PostgreSQL.
# Voraussetzungen: root, lokales PostgreSQL (Benutzer postgres), uv und das Backend unter ../../backend.
# Aufruf: sudo bash deploy/tests/test_backup_restore.sh
set -uo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd -- "${HERE}/../.." && pwd)"
ROOT="$(mktemp -d)"
DB="nexora_bt"
API_ROLE="nexora_bt_api"
WORKER_ROLE="nexora_bt_worker"
PASSWORD="bt-$(head -c 12 /dev/urandom | od -An -tx1 | tr -d ' \n')"
FAILURES=0
PASSED=0

cleanup() {
  runuser -u postgres -- psql -qtA -d postgres -c "DROP DATABASE IF EXISTS ${DB}" >/dev/null 2>&1
  if [[ -n "$ROOT" && -d "$ROOT" ]]; then
    rm -rf -- "${ROOT:?}"
  fi
}
trap cleanup EXIT

check() {
  local name="$1"
  shift
  if "$@"; then
    PASSED=$((PASSED + 1))
    printf '  ok    %s\n' "$name"
  else
    FAILURES=$((FAILURES + 1))
    printf '  FEHLER %s\n' "$name"
  fi
}

psql_admin() { runuser -u postgres -- psql -v ON_ERROR_STOP=1 -qtA "$@"; }
count_assets() { psql_admin -d "$DB" -c "SELECT count(*) FROM asset"; }

# ------------------------------------------------------------------ Umgebung
psql_admin -d postgres -c "DROP DATABASE IF EXISTS ${DB}" >/dev/null
for role in "$API_ROLE" "$WORKER_ROLE"; do
  if [[ -z "$(psql_admin -d postgres -c "SELECT 1 FROM pg_roles WHERE rolname = '${role}'")" ]]; then
    psql_admin -d postgres -c "CREATE ROLE ${role} LOGIN" >/dev/null
  fi
done
psql_admin -d postgres -c "ALTER ROLE ${API_ROLE} PASSWORD '${PASSWORD}'" >/dev/null
psql_admin -d postgres -c "CREATE DATABASE ${DB} OWNER ${API_ROLE}" >/dev/null

mkdir -p "${ROOT}/etc/nexora/secrets" "${ROOT}/var/lib/nexora/reports" "${ROOT}/opt/nexora/current"
echo "9.9.9" >"${ROOT}/opt/nexora/current/VERSION"
(cd "${REPO}/backend" && uv run --quiet python -c \
  "from nexora.security.secretbox import generate_master_key; print(generate_master_key())") \
  >"${ROOT}/etc/nexora/secrets/master.key"
chmod 0400 "${ROOT}/etc/nexora/secrets/master.key"
cat >"${ROOT}/etc/nexora/nexora.toml" <<TOML
environment = "test"
[database]
url = "postgresql+asyncpg://${API_ROLE}:${PASSWORD}@127.0.0.1:5432/${DB}"
[security]
master_key_file = "${ROOT}/etc/nexora/secrets/master.key"
[logging]
format = "text"
TOML
cat >"${ROOT}/manage" <<WRAPPER
#!/bin/sh
cd "${REPO}/backend" && NEXORA_CONFIG_FILE="${ROOT}/etc/nexora/nexora.toml" exec uv run --quiet nexora-manage "\$@"
WRAPPER
chmod +x "${ROOT}/manage"

export NEXORA_INSTALL_ROOT="$ROOT" NEXORA_DB_NAME="$DB" NEXORA_SYSTEMCTL=true \
  NEXORA_MANAGE="${ROOT}/manage" NEXORA_SERVICE_USER="$API_ROLE" NEXORA_WORKER_USER="$WORKER_ROLE"

"${ROOT}/manage" migrate >/dev/null || { echo "Migration fehlgeschlagen"; exit 1; }
(cd "${REPO}/backend" && NEXORA_CONFIG_FILE="${ROOT}/etc/nexora/nexora.toml" uv run --quiet python - <<'PY'
import asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker
from nexora.core.config import load_settings
from nexora.db.models import Asset, AssetType
from nexora.db.session import create_engine
from nexora.jobs.discovery import secret_store

async def main() -> None:
    settings = load_settings()
    engine = create_engine(settings.database)
    async with async_sessionmaker(engine)() as db:
        db.add(Asset(name="pve1", asset_type=AssetType.PVE_NODE))
        db.add(Asset(name="nas", asset_type=AssetType.NAS))
        await secret_store(settings).create(db, "test", "geheim")
        await db.commit()
    await engine.dispose()

asyncio.run(main())
PY
) || { echo "Testdaten konnten nicht angelegt werden"; exit 1; }
echo "Bericht" >"${ROOT}/var/lib/nexora/reports/nexora-gesamt-1.pdf"

echo "backup.sh / restore.sh"
# ------------------------------------------------------------------ Sicherung
BACKUPS="${ROOT}/backups"
check "Sicherung läuft" bash "${REPO}/deploy/backup.sh" --dir "$BACKUPS" --with-reports \
  --export-key "${ROOT}/exportierter.key" --keep 2
ARCHIVE="$(find "$BACKUPS" -name 'nexora-backup-*.tar.gz' | head -n1)"
check "Archiv und Prüfsumme vorhanden" test -s "$ARCHIVE" -a -s "${ARCHIVE}.sha256"
check "Archiv nur für root lesbar" test "$(stat -c %a "$ARCHIVE")" = 600
check "Master-Schlüssel nicht im Archiv" bash -c "! tar -tzf '$ARCHIVE' | grep -q master.key"
check "Schlüssel getrennt exportiert" cmp -s "${ROOT}/exportierter.key" "${ROOT}/etc/nexora/secrets/master.key"
check "Export überschreibt nichts" bash -c "! bash '${REPO}/deploy/backup.sh' --dir '$BACKUPS' \
  --export-key '${ROOT}/exportierter.key' >/dev/null 2>&1"
check "Manifest mit Version" bash -c "tar -xzOf '$ARCHIVE' --wildcards '*/MANIFEST' | grep -qx 'nexora_version=9.9.9'"

# Aufbewahrung: drei weitere Läufe, nur zwei bleiben
for _ in 1 2; do sleep 1.1; bash "${REPO}/deploy/backup.sh" --dir "$BACKUPS" --keep 2 >/dev/null 2>&1; done
check "Aufbewahrung behält 2 Sicherungen" \
  test "$(find "$BACKUPS" -name 'nexora-backup-*.tar.gz' | wc -l)" -eq 2
ARCHIVE="$(find "$BACKUPS" -name 'nexora-backup-*.tar.gz' | sort | head -n1)"
check "Ältestes Archiv ohne Prüfsummen-Waise" \
  test "$(find "$BACKUPS" -name '*.sha256' | wc -l)" -eq 2

# ------------------------------------------------------------------ Wiederherstellung
psql_admin -d "$DB" -c "DELETE FROM asset" >/dev/null
rm -f -- "${ROOT:?}/var/lib/nexora/reports/nexora-gesamt-1.pdf"
SAFETY="${ROOT}/safety"
check "Wiederherstellung läuft" bash "${REPO}/deploy/restore.sh" "$ARCHIVE" --yes --safety-dir "$SAFETY"
check "Assets wieder da" test "$(count_assets)" -eq 2
check "Tabellen gehören der API-Rolle" test \
  "$(psql_admin -d "$DB" -c "SELECT tableowner FROM pg_tables WHERE tablename = 'asset'")" = "$API_ROLE"
check "Worker hat Schreibrechte" test "$(psql_admin -d "$DB" -c \
  "SELECT has_table_privilege('${WORKER_ROLE}', 'asset', 'INSERT')")" = t
check "Sicherheitskopie des vorherigen Stands" bash -c "ls '$SAFETY'/vor-wiederherstellung-*.dump >/dev/null"
check "Schlüssel passt" "${ROOT}/manage" check-secrets

# Falscher Schlüssel: Wiederherstellung warnt, Geheimnisse unlesbar
(cd "${REPO}/backend" && uv run --quiet python -c \
  "from nexora.security.secretbox import generate_master_key; print(generate_master_key())") \
  >"${ROOT}/falsch.key"
OUTPUT="$(bash "${REPO}/deploy/restore.sh" "$ARCHIVE" --yes --safety-dir "$SAFETY" \
  --key "${ROOT}/falsch.key" 2>&1)"
check "Warnung bei falschem Schlüssel" grep -q "passt nicht zur Sicherung" <<<"$OUTPUT"
check "Mit richtigem Schlüssel wieder lesbar" bash "${REPO}/deploy/restore.sh" "$ARCHIVE" --yes \
  --safety-dir "$SAFETY" --key "${ROOT}/exportierter.key"
check "Schlüssel passt wieder" "${ROOT}/manage" check-secrets

# Manipuliertes Archiv
cp "$ARCHIVE" "${ROOT}/kaputt.tar.gz"
cp "${ARCHIVE}.sha256" "${ROOT}/kaputt.tar.gz.sha256"
sed -i "s/$(basename "$ARCHIVE")/kaputt.tar.gz/" "${ROOT}/kaputt.tar.gz.sha256"
printf 'x' >>"${ROOT}/kaputt.tar.gz"
psql_admin -d "$DB" -c "DELETE FROM asset WHERE name = 'nas'" >/dev/null
check "Manipuliertes Archiv abgelehnt" bash -c "! bash '${REPO}/deploy/restore.sh' '${ROOT}/kaputt.tar.gz' --yes \
  --safety-dir '$SAFETY' >/dev/null 2>&1"
check "Datenbank unverändert nach Ablehnung" test "$(count_assets)" -eq 1

# Archiv mit symbolischem Link
mkdir -p "${ROOT}/boese/nexora-backup-x"
ln -s /etc/shadow "${ROOT}/boese/nexora-backup-x/database.dump"
tar -C "${ROOT}/boese" -czf "${ROOT}/boese.tar.gz" nexora-backup-x
check "Links im Archiv abgelehnt" bash -c "! bash '${REPO}/deploy/restore.sh' '${ROOT}/boese.tar.gz' --yes \
  --safety-dir '$SAFETY' >/dev/null 2>&1"
check "Ohne Terminal und ohne --yes abgebrochen" bash -c "! bash '${REPO}/deploy/restore.sh' '$ARCHIVE' \
  </dev/null >/dev/null 2>&1"

# Berichte mitsichern und zurückspielen
echo "Bericht" >"${ROOT}/var/lib/nexora/reports/nexora-gesamt-2.pdf"
sleep 1.1
bash "${REPO}/deploy/backup.sh" --dir "${ROOT}/mit-berichten" --with-reports >/dev/null 2>&1
rm -f -- "${ROOT:?}/var/lib/nexora/reports/nexora-gesamt-2.pdf"
WITH_REPORTS="$(find "${ROOT}/mit-berichten" -name 'nexora-backup-*.tar.gz' | head -n1)"
check "Wiederherstellung mit Berichten" bash "${REPO}/deploy/restore.sh" "$WITH_REPORTS" --yes \
  --safety-dir "$SAFETY"
check "Bericht wieder vorhanden" test -s "${ROOT}/var/lib/nexora/reports/nexora-gesamt-2.pdf"

printf '\n%s bestanden, %s fehlgeschlagen\n' "$PASSED" "$FAILURES"
((FAILURES == 0))
