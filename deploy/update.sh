#!/usr/bin/env bash
# Nexora – Aktualisierung mit Sicherung und automatischem Rollback
#
# Aufruf aus dem entpackten Release-Verzeichnis der NEUEN Version:
#   sudo ./update.sh
#
# Ablauf:
#   1. Sicherung von Datenbank und Konfiguration (backup.sh)
#   2. Installation der neuen Version (install.sh --yes, bisherige Werte bleiben)
#   3. Prüfung: API antwortet, Version stimmt, Worker läuft
#   4. Bei einem Fehler: vorherige Version aktivieren und Datenbank aus der
#      Sicherung von Schritt 1 wiederherstellen

set -Eeuo pipefail
umask 022

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SCRIPT_DIR
readonly PREFIX="/opt/nexora"
readonly BACKUP_DIR="/var/backups/nexora/vor-update"
SYSTEMCTL="${NEXORA_SYSTEMCTL:-systemctl}"
HEALTH_URL="${NEXORA_HEALTH_URL:-http://127.0.0.1:8100/api/v1/health}"
INSTALLER="${NEXORA_INSTALLER:-${SCRIPT_DIR}/install.sh}"   # nur für automatische Tests
BACKUP="${NEXORA_BACKUP:-${SCRIPT_DIR}/deploy/backup.sh}"     # nur für automatische Tests
RESTORE="${NEXORA_RESTORE:-${SCRIPT_DIR}/deploy/restore.sh}"  # nur für automatische Tests
MANAGE="${NEXORA_MANAGE:-/usr/local/sbin/nexora-manage}"     # nur für automatische Tests
ROOT="${NEXORA_INSTALL_ROOT:-}"                              # nur für automatische Tests

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWarnung:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mFehler:\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'USAGE'
Verwendung: sudo ./update.sh [--no-rollback]

  --no-rollback   bei einem Fehler nichts zurücksetzen (zur Fehlersuche)
  -h, --help      diese Hilfe

Hostname, IP-Adresse und Konfiguration der bestehenden Installation bleiben erhalten.
USAGE
}

ROLLBACK=1
while (($#)); do
  case "$1" in
    --no-rollback) ROLLBACK=0; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "Unbekannte Option: $1" ;;
  esac
done

[[ -n "$ROOT" || $EUID -eq 0 ]] || die "Bitte mit sudo bzw. als root ausführen."
CURRENT_LINK="${ROOT}${PREFIX}/current"
[[ -L "$CURRENT_LINK" ]] || die "Keine bestehende Installation gefunden – bitte install.sh verwenden."
NEW_VERSION="$(cat "${SCRIPT_DIR}/VERSION")"
PREVIOUS_TARGET="$(readlink "$CURRENT_LINK")"
PREVIOUS_VERSION="$(cat "${CURRENT_LINK}/VERSION" 2>/dev/null || echo unbekannt)"
log "Aktualisierung ${PREVIOUS_VERSION} → ${NEW_VERSION}"
if [[ "$PREVIOUS_VERSION" == "$NEW_VERSION" ]]; then
  warn "Version ${NEW_VERSION} ist bereits installiert; sie wird neu eingespielt."
fi

log "Sicherung vor der Aktualisierung"
"$BACKUP" --dir "${ROOT}${BACKUP_DIR}" --keep 5 || die "Sicherung fehlgeschlagen – keine Änderung."
ARCHIVE="$(find "${ROOT}${BACKUP_DIR}" -maxdepth 1 -name 'nexora-backup-*.tar.gz' -printf '%f\n' \
  | sort | tail -n1)"
[[ -n "$ARCHIVE" ]] || die "Sicherung nicht gefunden – keine Änderung."
ARCHIVE="${ROOT}${BACKUP_DIR}/${ARCHIVE}"

health_ok() {
  # Der öffentliche Health-Endpunkt nennt bewusst keine Version; die prüft nexora-manage.
  local _ body
  for _ in $(seq 1 30); do
    if body="$(curl -fsS --max-time 2 "$HEALTH_URL" 2>/dev/null)" \
      && grep -q '"status":"ok"' <<<"${body// /}"; then
      return 0
    fi
    sleep 1
  done
  return 1
}

version_ok() {
  local status
  status="$("$MANAGE" status 2>/dev/null)" || return 1
  grep -q "\"version\": \"${NEW_VERSION}\"" <<<"$status"
}

rollback() {
  warn "Aktualisierung fehlgeschlagen – setze auf ${PREVIOUS_VERSION} zurück."
  ln -sfn "$PREVIOUS_TARGET" "${CURRENT_LINK}.rollback"
  mv -Tf "${CURRENT_LINK}.rollback" "$CURRENT_LINK"
  # Die neue Version hat eventuell schon migriert: Datenbank aus der Sicherung
  if "$RESTORE" "$ARCHIVE" --yes --keep-config; then
    log "Version ${PREVIOUS_VERSION} mit dem Datenstand vor der Aktualisierung wieder aktiv."
  else
    warn "Wiederherstellung fehlgeschlagen. Sicherung: ${ARCHIVE}"
    warn "Manuell: sudo nexora-restore ${ARCHIVE}"
  fi
}

status=0
log "Neue Version installieren"
"$INSTALLER" --yes || status=$?
if ((status == 0)); then
  log "Funktion prüfen"
  if ! health_ok; then
    warn "Die API antwortet nicht oder meldet einen Fehler."
    status=1
  elif ! version_ok; then
    warn "Die aktive Version ist nicht ${NEW_VERSION}."
    status=1
  elif ! "$SYSTEMCTL" is-active --quiet nexora-worker.service; then
    warn "Der Worker läuft nicht."
    status=1
  fi
fi

if ((status != 0)); then
  if ((ROLLBACK)); then
    rollback
  else
    warn "Kein Rollback (--no-rollback). Sicherung: ${ARCHIVE}"
  fi
  exit 1
fi
log "Nexora ${NEW_VERSION} ist aktiv. Sicherung vor der Aktualisierung: ${ARCHIVE}"
