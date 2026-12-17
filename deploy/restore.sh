#!/usr/bin/env bash
# Nexora – Wiederherstellung aus einer Sicherung von backup.sh
#
#   sudo /opt/nexora/current/deploy/restore.sh ARCHIV [--key DATEI] [--yes]
#
# Ersetzt die Datenbank vollständig durch den Stand der Sicherung. Vorher wird der
# aktuelle Stand als Sicherheitskopie abgelegt. Danach laufen die Migrationen der
# installierten Version, die Dienste werden gestartet und der Master-Schlüssel geprüft.

set -Eeuo pipefail
umask 077

ROOT="${NEXORA_INSTALL_ROOT:-}"          # nur für automatische Tests
CONFIG_DIR="${ROOT}/etc/nexora"
SECRETS_DIR="${CONFIG_DIR}/secrets"
MASTER_KEY="${SECRETS_DIR}/master.key"
DATA_DIR="${ROOT}/var/lib/nexora"
DB_NAME="${NEXORA_DB_NAME:-nexora}"       # nur für automatische Tests
SERVICE_USER="${NEXORA_SERVICE_USER:-nexora-api}"    # nur für automatische Tests
WORKER_USER="${NEXORA_WORKER_USER:-nexora-worker}"   # nur für automatische Tests
SECRETS_GROUP="nexora-secrets"
SYSTEMCTL="${NEXORA_SYSTEMCTL:-systemctl}"  # nur für automatische Tests
MANAGE="${NEXORA_MANAGE:-/usr/local/sbin/nexora-manage}"
PG_RUN=(runuser -u postgres --)
[[ -n "${NEXORA_PG_AS_CURRENT_USER:-}" ]] && PG_RUN=()   # nur für automatische Tests
SAFETY_DIR="/var/backups/nexora"
ARCHIVE=""
KEY_FILE=""
ASSUME_YES=0
RESTORE_CONFIG=1
WORK=""
SAFETY="(keine – die Datenbank existierte nicht)"
CHANGING=0

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWarnung:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mFehler:\033[0m %s\n' "$*" >&2; exit 1; }

cleanup() {
  local code=$?
  if ((CHANGING)) && ((code != 0)); then
    warn "Wiederherstellung fehlgeschlagen. Vorheriger Stand: ${SAFETY}"
    warn "(mit pg_restore einspielbar). Die Dienste bleiben angehalten."
  fi
  if [[ -n "$WORK" && -d "$WORK" ]]; then
    rm -rf -- "${WORK:?}"
  fi
}
trap cleanup EXIT

usage() {
  cat <<'USAGE'
Verwendung: sudo restore.sh ARCHIV [Optionen]

  --key DATEI          Master-Schlüssel aus DATEI einspielen (sonst bleibt der vorhandene)
  --keep-config        aktuelle nexora.toml behalten (Standard: aus der Sicherung)
  --safety-dir VERZ.   Ablage der Sicherheitskopie vor dem Überschreiben
                       (Standard: /var/backups/nexora)
  -y, --yes            ohne Rückfrage
  -h, --help           diese Hilfe
USAGE
}

while (($#)); do
  case "$1" in
    --key) KEY_FILE="${2:?--key braucht eine Datei}"; shift 2 ;;
    --keep-config) RESTORE_CONFIG=0; shift ;;
    --safety-dir) SAFETY_DIR="${2:?--safety-dir braucht ein Verzeichnis}"; shift 2 ;;
    -y|--yes) ASSUME_YES=1; shift ;;
    -h|--help) usage; exit 0 ;;
    -*) usage >&2; die "Unbekannte Option: $1" ;;
    *) [[ -z "$ARCHIVE" ]] || die "Nur ein Archiv angeben."; ARCHIVE="$1"; shift ;;
  esac
done

[[ -n "$ARCHIVE" ]] || { usage >&2; exit 2; }
[[ -n "$ROOT" || $EUID -eq 0 ]] || die "Bitte mit sudo bzw. als root ausführen."
[[ -f "$ARCHIVE" ]] || die "Archiv nicht gefunden: ${ARCHIVE}"
[[ -z "$KEY_FILE" || -r "$KEY_FILE" ]] || die "Schlüsseldatei nicht lesbar: ${KEY_FILE}"

if [[ -f "${ARCHIVE}.sha256" ]]; then
  log "Prüfsumme kontrollieren"
  (cd "$(dirname "$ARCHIVE")" && sha256sum --quiet -c "$(basename "$ARCHIVE").sha256") \
    || die "Prüfsumme stimmt nicht – Archiv beschädigt oder verändert."
else
  warn "Keine Prüfsummendatei (${ARCHIVE}.sha256) gefunden."
fi

# Nur reguläre Dateien und Verzeichnisse mit relativen Pfaden zulassen
if tar -tzvf "$ARCHIVE" | cut -c1 | grep -qv '^[d-]$'; then
  die "Das Archiv enthält Links oder Gerätedateien und wird nicht entpackt."
fi
if tar -tzf "$ARCHIVE" | grep -Eq '(^/|(^|/)\.\.(/|$))'; then
  die "Das Archiv enthält unsichere Pfade."
fi
WORK="$(mktemp -d)"
tar -C "$WORK" --no-same-owner --no-same-permissions -xzf "$ARCHIVE"
mapfile -t dirs < <(find "$WORK" -mindepth 1 -maxdepth 1)
if ((${#dirs[@]} != 1)) || [[ ! -d "${dirs[0]}" ]]; then
  die "Unerwartetes Archivformat."
fi
STAGE="${dirs[0]}"
[[ -f "${STAGE}/MANIFEST" && -s "${STAGE}/database.dump" ]] \
  || die "Das Archiv enthält keine Nexora-Sicherung."
grep -qx 'format=1' "${STAGE}/MANIFEST" || die "Unbekanntes Sicherungsformat."
manifest() { sed -n "s/^$1=//p" "${STAGE}/MANIFEST" | head -n1; }

printf '\n  Sicherung vom:      %s\n' "$(manifest created)"
printf '  Nexora-Version:     %s\n' "$(manifest nexora_version)"
printf '  Master-Schlüssel:   %s\n\n' "$(manifest master_key_id)"

if ((ASSUME_YES == 0)); then
  [[ -t 0 ]] || die "Ohne Terminal bitte --yes angeben."
  read -r -p "Die aktuelle Datenbank wird ersetzt. Fortfahren? [j/N] " answer
  [[ "$answer" =~ ^[jJyY]$ ]] || die "Abgebrochen."
fi

psql_admin() { "${PG_RUN[@]}" psql -v ON_ERROR_STOP=1 -qtA "$@"; }

log "Dienste anhalten"
"$SYSTEMCTL" stop nexora-worker.service nexora-api.service || true

install -d -m 0700 "$SAFETY_DIR"
if [[ -n "$(psql_admin -d postgres -c "SELECT 1 FROM pg_database WHERE datname = '${DB_NAME}'")" ]]; then
  SAFETY="${SAFETY_DIR}/vor-wiederherstellung-$(date +%Y%m%d-%H%M%S).dump"
  log "Aktuellen Stand sichern: ${SAFETY}"
  "${PG_RUN[@]}" pg_dump --format=custom --no-owner --no-privileges "$DB_NAME" >"$SAFETY" \
    || die "Sicherheitskopie fehlgeschlagen; nichts verändert."
  chmod 0600 "$SAFETY"
fi

CHANGING=1
log "Datenbank ${DB_NAME} neu anlegen"
psql_admin -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity
  WHERE datname = '${DB_NAME}' AND pid <> pg_backend_pid()" >/dev/null
psql_admin -d postgres -c "DROP DATABASE IF EXISTS \"${DB_NAME}\""
psql_admin -d postgres -c "CREATE DATABASE \"${DB_NAME}\" OWNER \"${SERVICE_USER}\"
  ENCODING 'UTF8' TEMPLATE template0"
psql_admin -d postgres -c "REVOKE ALL ON DATABASE \"${DB_NAME}\" FROM PUBLIC"

log "Sicherung einspielen"
# Als Eigentümer der Datenbank einspielen, damit die Tabellen nexora-api gehören
"${PG_RUN[@]}" pg_restore --no-owner --no-privileges --role="$SERVICE_USER" --exit-on-error \
  -d "$DB_NAME" <"${STAGE}/database.dump"

log "Rechte für den Worker setzen"
psql_admin -d "$DB_NAME" >/dev/null <<SQL
GRANT CONNECT ON DATABASE "${DB_NAME}" TO "${WORKER_USER}";
GRANT USAGE ON SCHEMA public TO "${WORKER_USER}";
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "${WORKER_USER}";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "${WORKER_USER}";
ALTER DEFAULT PRIVILEGES FOR ROLE "${SERVICE_USER}" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "${WORKER_USER}";
ALTER DEFAULT PRIVILEGES FOR ROLE "${SERVICE_USER}" IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO "${WORKER_USER}";
SQL

if ((RESTORE_CONFIG)) && [[ -f "${STAGE}/config/nexora.toml" ]]; then
  log "Konfiguration einspielen (bisherige: nexora.toml.vor-wiederherstellung)"
  if [[ -f "${CONFIG_DIR}/nexora.toml" ]]; then
    cp -f "${CONFIG_DIR}/nexora.toml" "${CONFIG_DIR}/nexora.toml.vor-wiederherstellung"
  fi
  install -m 0644 "${STAGE}/config/nexora.toml" "${CONFIG_DIR}/nexora.toml"
fi
if [[ -d "${STAGE}/reports" ]]; then
  log "PDF-Berichte einspielen"
  install -d -m 2770 "${DATA_DIR}/reports"
  cp -a "${STAGE}/reports/." "${DATA_DIR}/reports/"
  if [[ -z "$ROOT" ]]; then
    chown -R "${WORKER_USER}:${SERVICE_USER}" "${DATA_DIR}/reports"
  fi
fi
if [[ -n "$KEY_FILE" ]]; then
  log "Master-Schlüssel einspielen"
  install -d -m 0750 "$SECRETS_DIR"
  install -m 0440 "$KEY_FILE" "${MASTER_KEY}.new"
  if [[ -z "$ROOT" ]]; then
    chown "root:${SECRETS_GROUP}" "${MASTER_KEY}.new"
  fi
  mv -f "${MASTER_KEY}.new" "$MASTER_KEY"
fi

log "Datenbankmigrationen der installierten Version ausführen"
"$MANAGE" migrate
CHANGING=0

log "Master-Schlüssel prüfen"
if ! "$MANAGE" check-secrets; then
  warn "Der Master-Schlüssel passt nicht zur Sicherung (ID laut Sicherung: $(manifest master_key_id))."
  warn "Gespeicherte Tokens und SSH-Schlüssel sind so unlesbar. Mit --key den passenden"
  warn "Schlüssel einspielen oder die Zugänge in Nexora neu hinterlegen."
fi

log "Dienste starten"
"$SYSTEMCTL" start nexora-api.service nexora-worker.service
log "Wiederherstellung abgeschlossen. Sicherheitskopie des vorherigen Stands: ${SAFETY}"
