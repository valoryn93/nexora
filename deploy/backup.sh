#!/usr/bin/env bash
# Nexora – Sicherung von Datenbank und Konfiguration
#
#   sudo /opt/nexora/current/deploy/backup.sh [Optionen]
#
# Erstellt ein Archiv mit Datenbank-Dump (pg_dump, Custom-Format), Konfiguration und
# optional den PDF-Berichten. Der Master-Schlüssel ist bewusst NICHT im Archiv: Er
# entschlüsselt die gespeicherten Geheimnisse und gehört getrennt aufbewahrt
# (Option --export-key schreibt ihn einmalig in eine eigene Datei).

set -Eeuo pipefail
umask 077

ROOT="${NEXORA_INSTALL_ROOT:-}"          # nur für automatische Tests
CONFIG_DIR="${ROOT}/etc/nexora"
MASTER_KEY="${CONFIG_DIR}/secrets/master.key"
DATA_DIR="${ROOT}/var/lib/nexora"
DB_NAME="${NEXORA_DB_NAME:-nexora}"       # nur für automatische Tests
PG_RUN=(runuser -u postgres --)
[[ -n "${NEXORA_PG_AS_CURRENT_USER:-}" ]] && PG_RUN=()   # nur für automatische Tests
DEST="/var/backups/nexora"
KEEP=14
WITH_REPORTS=0
EXPORT_KEY=""
WORK=""

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWarnung:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mFehler:\033[0m %s\n' "$*" >&2; exit 1; }

cleanup() {
  if [[ -n "$WORK" && -d "$WORK" ]]; then
    rm -rf -- "${WORK:?}"
  fi
}
trap cleanup EXIT

usage() {
  cat <<'USAGE'
Verwendung: sudo backup.sh [Optionen]

  --dir VERZEICHNIS     Zielverzeichnis (Standard: /var/backups/nexora)
  --keep ANZAHL         so viele Sicherungen behalten, ältere löschen (Standard: 14, 0 = alle)
  --with-reports        PDF-Berichte mitsichern
  --export-key DATEI    Master-Schlüssel zusätzlich in DATEI schreiben (getrennt aufbewahren!)
  -h, --help            diese Hilfe

Wiederherstellen: sudo restore.sh ARCHIV
USAGE
}

while (($#)); do
  case "$1" in
    --dir) DEST="${2:?--dir braucht ein Verzeichnis}"; shift 2 ;;
    --keep) KEEP="${2:?--keep braucht eine Zahl}"; shift 2 ;;
    --with-reports) WITH_REPORTS=1; shift ;;
    --export-key) EXPORT_KEY="${2:?--export-key braucht eine Datei}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "Unbekannte Option: $1" ;;
  esac
done

[[ "$KEEP" =~ ^[0-9]+$ ]] || die "--keep erwartet eine Zahl."
[[ -n "$ROOT" || $EUID -eq 0 ]] || die "Bitte mit sudo bzw. als root ausführen."
[[ -f "${CONFIG_DIR}/nexora.toml" ]] \
  || die "Keine Nexora-Installation gefunden (${CONFIG_DIR}/nexora.toml fehlt)."
[[ -z "$EXPORT_KEY" || ! -e "$EXPORT_KEY" ]] || die "${EXPORT_KEY} existiert bereits; nicht überschrieben."

STAMP="$(date +%Y%m%d-%H%M%S)"
WORK="$(mktemp -d)"
NAME="nexora-backup-${STAMP}"
STAGE="${WORK}/${NAME}"
mkdir -p "${STAGE}/config"

log "Datenbank ${DB_NAME} sichern"
# pg_dump läuft als postgres; die Ausgabe schreibt root direkt ins Arbeitsverzeichnis.
"${PG_RUN[@]}" pg_dump --format=custom --no-owner --no-privileges "$DB_NAME" \
  >"${STAGE}/database.dump" || die "pg_dump fehlgeschlagen."
[[ -s "${STAGE}/database.dump" ]] || die "Der Datenbank-Dump ist leer."

log "Konfiguration sichern"
for file in nexora.toml install.conf ca-root.crt; do
  if [[ -f "${CONFIG_DIR}/${file}" ]]; then
    cp -p "${CONFIG_DIR}/${file}" "${STAGE}/config/"
  fi
done

if ((WITH_REPORTS)) && [[ -d "${DATA_DIR}/reports" ]]; then
  log "PDF-Berichte sichern"
  cp -a "${DATA_DIR}/reports" "${STAGE}/reports"
fi

VERSION="unbekannt"
if [[ -f "${ROOT}/opt/nexora/current/VERSION" ]]; then
  VERSION="$(cat "${ROOT}/opt/nexora/current/VERSION")"
fi
KEY_ID="kein Schlüssel"
if [[ -r "$MASTER_KEY" ]]; then
  # Prüfsumme statt Schlüssel: zeigt beim Wiederherstellen, ob der richtige Schlüssel vorliegt
  KEY_ID="$(sha256sum "$MASTER_KEY" | cut -c1-16)"
fi
cat >"${STAGE}/MANIFEST" <<MANIFEST
format=1
created=$(date --iso-8601=seconds)
nexora_version=${VERSION}
database=${DB_NAME}
master_key_id=${KEY_ID}
reports=${WITH_REPORTS}
MANIFEST

install -d -m 0700 "$DEST"
ARCHIVE="${DEST}/${NAME}.tar.gz"
tar -C "$WORK" -czf "${ARCHIVE}.part" "$NAME"
chmod 0600 "${ARCHIVE}.part"
mv -f "${ARCHIVE}.part" "$ARCHIVE"
(cd "$DEST" && sha256sum "${NAME}.tar.gz" >"${NAME}.tar.gz.sha256")
chmod 0600 "${ARCHIVE}.sha256"
log "Sicherung erstellt: ${ARCHIVE} ($(du -h "$ARCHIVE" | cut -f1))"

if [[ -n "$EXPORT_KEY" ]]; then
  [[ -r "$MASTER_KEY" ]] || die "Master-Schlüssel nicht lesbar: ${MASTER_KEY}"
  install -m 0400 "$MASTER_KEY" "$EXPORT_KEY"
  warn "Master-Schlüssel nach ${EXPORT_KEY} geschrieben. Getrennt vom Archiv aufbewahren"
  warn "(z. B. im Passwortmanager) und die Datei danach hier löschen."
fi

if ((KEEP > 0)); then
  mapfile -t old < <(find "$DEST" -maxdepth 1 -type f -name 'nexora-backup-*.tar.gz' -printf '%f\n' \
    | sort -r | tail -n +$((KEEP + 1)))
  for old_name in "${old[@]}"; do
    [[ "$old_name" =~ ^nexora-backup-[0-9-]+\.tar\.gz$ ]] || continue
    log "Alte Sicherung entfernen: ${old_name}"
    rm -f -- "${DEST:?}/${old_name:?}" "${DEST:?}/${old_name:?}.sha256"
  done
fi

if [[ "$KEY_ID" != "kein Schlüssel" ]]; then
  printf '\n  Master-Schlüssel-ID: %s\n' "$KEY_ID"
  printf '  Der Schlüssel ist NICHT im Archiv. Ohne ihn sind gespeicherte Geheimnisse\n'
  printf '  (Tokens, SSH-Schlüssel, Zwei-Faktor) nach einer Wiederherstellung unlesbar.\n\n'
fi
