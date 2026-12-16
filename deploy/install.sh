#!/usr/bin/env bash
# Nexora – Installation und Aktualisierung auf Debian 13 (amd64)
#
# Aufruf aus dem entpackten Release-Verzeichnis:
#   sudo ./install.sh --hostname nexora.lan [--address 192.168.10.40]
#
# Das Skript ist wiederholbar: Ein erneuter Lauf installiert die Version aus
# diesem Archiv, ohne bestehende Konfiguration oder Daten zu überschreiben.

set -Eeuo pipefail
umask 022

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
readonly SCRIPT_DIR
readonly PREFIX="/opt/nexora"
readonly CONFIG_DIR="/etc/nexora"
readonly CONFIG_FILE="${CONFIG_DIR}/nexora.toml"
readonly DATA_DIR="/var/lib/nexora"
readonly SERVICE_USER="nexora-api"
readonly WORKER_USER="nexora-worker"
readonly UNITS=(nexora-api.service nexora-worker.service)
readonly SECRETS_GROUP="nexora-secrets"
readonly SECRETS_DIR="${CONFIG_DIR}/secrets"
readonly MASTER_KEY="${SECRETS_DIR}/master.key"
readonly DB_NAME="nexora"
readonly UNIT_DIR="/etc/systemd/system"
readonly CADDYFILE="/etc/caddy/Caddyfile"
readonly CADDY_ROOT_CA="/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt"
readonly PUBLIC_CA="${CONFIG_DIR}/ca-root.crt"
readonly MANAGED_MARKER="# Verwaltet von Nexora"
readonly MIN_FREE_MB=1024
readonly APT_PACKAGES=(postgresql python3 python3-venv caddy curl ca-certificates)

HOSTNAME_ARG=""
ADDRESS_ARG=""
VERSION=""
ADMIN_OUTPUT=""
MASTER_KEY_CREATED=0
TARGET=""
ACTIVATED=0

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWarnung:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mFehler:\033[0m %s\n' "$*" >&2; exit 1; }

on_error() {
  local exit_code=$? line=$1
  printf '\033[1;31mFehler:\033[0m Installation in Zeile %s abgebrochen (Exitcode %s).\n' \
    "$line" "$exit_code" >&2
  if ((ACTIVATED == 0)) && [[ -n "$TARGET" && -d "$TARGET" ]]; then
    rm -rf -- "$TARGET"
    printf 'Unvollständige Installation entfernt; die vorherige Version bleibt aktiv.\n' >&2
  fi
  exit "$exit_code"
}
trap 'on_error $LINENO' ERR

usage() {
  cat <<'USAGE'
Verwendung: sudo ./install.sh --hostname NAME [--address IP]

  --hostname NAME   DNS-Name, unter dem Nexora erreichbar ist (z. B. nexora.lan)
  --address IP      zusätzlich per IP-Adresse erreichbar (Zertifikat enthält die IP)
  -h, --help        diese Hilfe
USAGE
}

parse_args() {
  while (($#)); do
    case "$1" in
      --hostname) HOSTNAME_ARG="${2:-}"; shift 2 ;;
      --address)  ADDRESS_ARG="${2:-}"; shift 2 ;;
      -h|--help)  usage; exit 0 ;;
      *) usage; die "Unbekannte Option: $1" ;;
    esac
  done
  [[ -n "$HOSTNAME_ARG" ]] || { usage; die "--hostname ist erforderlich"; }
  # Nur gültige DNS-Namen (Buchstaben, Ziffern, Bindestrich, Punkt) – verhindert
  # Einschleusen von Caddyfile-Syntax.
  [[ "$HOSTNAME_ARG" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$ ]] \
    || die "Ungültiger Hostname: $HOSTNAME_ARG"
  if [[ -n "$ADDRESS_ARG" ]]; then
    [[ "$ADDRESS_ARG" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "Ungültige IPv4-Adresse: $ADDRESS_ARG"
    local octet
    IFS=. read -r -a octets <<<"$ADDRESS_ARG"
    for octet in "${octets[@]}"; do ((octet <= 255)) || die "Ungültige IPv4-Adresse: $ADDRESS_ARG"; done
  fi
}

check_system() {
  log "Systemvoraussetzungen prüfen"
  ((EUID == 0)) || die "Bitte als root ausführen (sudo)."
  [[ -r /etc/os-release ]] || die "/etc/os-release fehlt."
  # shellcheck disable=SC1091
  . /etc/os-release
  [[ "${ID:-}" == "debian" && "${VERSION_ID:-}" == "13" ]] \
    || die "Nur Debian 13 wird unterstützt (gefunden: ${PRETTY_NAME:-unbekannt})."
  [[ "$(dpkg --print-architecture)" == "amd64" ]] || die "Nur amd64 wird unterstützt."
  [[ -d /run/systemd/system ]] || die "systemd läuft nicht."
  local free_mb
  free_mb=$(df -Pm / | awk 'NR==2 {print $4}')
  ((free_mb >= MIN_FREE_MB)) || die "Zu wenig freier Speicher: ${free_mb} MB (mindestens ${MIN_FREE_MB} MB)."
}

check_release() {
  log "Release-Archiv prüfen"
  [[ -f "${SCRIPT_DIR}/VERSION" ]] || die "VERSION fehlt – bitte aus dem entpackten Release starten."
  VERSION="$(<"${SCRIPT_DIR}/VERSION")"
  [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+([-+][0-9A-Za-z.-]+)?$ ]] || die "Ungültige Version: $VERSION"
  (cd "$SCRIPT_DIR" && sha256sum --quiet --strict -c SHA256SUMS) \
    || die "Prüfsummen stimmen nicht – Archiv beschädigt oder verändert."
  log "Version ${VERSION}"
}

install_packages() {
  log "Systempakete installieren"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq --no-install-recommends "${APT_PACKAGES[@]}" >/dev/null
  python3 -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 13) else 1)' \
    || die "Python 3.13 erwartet."
}

create_user_and_dirs() {
  log "Systembenutzer und Verzeichnisse anlegen"
  if ! id -u "$SERVICE_USER" >/dev/null 2>&1; then
    useradd --system --home-dir "$DATA_DIR" --no-create-home --shell /usr/sbin/nologin \
      --user-group "$SERVICE_USER"
  fi
  if ! id -u "$WORKER_USER" >/dev/null 2>&1; then
    useradd --system --home-dir /nonexistent --no-create-home --shell /usr/sbin/nologin \
      --user-group "$WORKER_USER"
  fi
  if ! getent group "$SECRETS_GROUP" >/dev/null; then
    groupadd --system "$SECRETS_GROUP"
  fi
  usermod -a -G "$SECRETS_GROUP" "$SERVICE_USER"
  usermod -a -G "$SECRETS_GROUP" "$WORKER_USER"
  install -d -o root -g root -m 0755 "$PREFIX" "${PREFIX}/releases" "$CONFIG_DIR"
  install -d -o root -g "$SECRETS_GROUP" -m 0750 "$SECRETS_DIR"
  install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0750 "$DATA_DIR"
}

create_master_key() {
  if [[ -f "$MASTER_KEY" ]]; then
    log "Master-Schlüssel vorhanden, wird beibehalten"
    chown root:"$SECRETS_GROUP" "$MASTER_KEY"
    chmod 0440 "$MASTER_KEY"
    return
  fi
  log "Master-Schlüssel für gespeicherte Geheimnisse erzeugen"
  local tmp
  tmp="$(mktemp "${SECRETS_DIR}/.master.key.XXXXXX")"
  head -c 32 /dev/urandom | base64 -w0 >"$tmp"
  printf '\n' >>"$tmp"
  chown root:"$SECRETS_GROUP" "$tmp"
  chmod 0440 "$tmp"
  mv -f "$tmp" "$MASTER_KEY"
  MASTER_KEY_CREATED=1
}

install_release() {
  # Jede Installation bekommt ein eigenes Verzeichnis. Das venv entsteht direkt am
  # Zielort (venvs sind nicht verschiebbar); umgeschaltet wird erst am Ende per Symlink.
  TARGET="${PREFIX}/releases/${VERSION}-$(date +%Y%m%d%H%M%S)"
  log "Programmdateien nach ${TARGET} installieren"
  install -d -m 0755 "$TARGET"
  cp -a "${SCRIPT_DIR}/frontend" "${TARGET}/frontend"
  cp -a "${SCRIPT_DIR}/README.md" "${SCRIPT_DIR}/CHANGELOG.md" "${SCRIPT_DIR}/VERSION" "$TARGET/"

  python3 -m venv "${TARGET}/venv"
  "${TARGET}/venv/bin/python" -m pip install --quiet --no-index --disable-pip-version-check \
    --find-links "${SCRIPT_DIR}/wheels" --require-hashes -r "${SCRIPT_DIR}/requirements.txt"
  "${TARGET}/venv/bin/python" -m pip install --quiet --no-index --disable-pip-version-check \
    --no-deps "${SCRIPT_DIR}/wheels/nexora-${VERSION}-py3-none-any.whl"
  chown -R root:root "$TARGET"
  chmod -R go-w "$TARGET"
  "${TARGET}/venv/bin/nexora-manage" version >/dev/null \
    || die "Installierte Programmversion lässt sich nicht starten."
}

write_config() {
  if [[ -f "$CONFIG_FILE" ]]; then
    log "Konfiguration vorhanden, wird beibehalten: ${CONFIG_FILE}"
  else
    log "Konfiguration anlegen: ${CONFIG_FILE}"
    install -o root -g root -m 0644 "${SCRIPT_DIR}/deploy/config/nexora.toml" "$CONFIG_FILE"
  fi
  # Die Datei enthält keine Geheimnisse; API und Worker müssen sie lesen können.
  chown root:root "$CONFIG_FILE"
  chmod 0644 "$CONFIG_FILE"
}

setup_database() {
  log "PostgreSQL-Rolle und Datenbank einrichten"
  systemctl enable --now postgresql >/dev/null
  local psql=(runuser -u postgres -- psql -v ON_ERROR_STOP=1 -qtA)
  if [[ -z "$("${psql[@]}" -c "SELECT 1 FROM pg_roles WHERE rolname = '${SERVICE_USER}'")" ]]; then
    "${psql[@]}" -c "CREATE ROLE \"${SERVICE_USER}\" LOGIN"
  fi
  if [[ -z "$("${psql[@]}" -c "SELECT 1 FROM pg_roles WHERE rolname = '${WORKER_USER}'")" ]]; then
    "${psql[@]}" -c "CREATE ROLE \"${WORKER_USER}\" LOGIN"
  fi
  if [[ -z "$("${psql[@]}" -c "SELECT 1 FROM pg_database WHERE datname = '${DB_NAME}'")" ]]; then
    "${psql[@]}" -c "CREATE DATABASE \"${DB_NAME}\" OWNER \"${SERVICE_USER}\" ENCODING 'UTF8' TEMPLATE template0"
    "${psql[@]}" -c "REVOKE ALL ON DATABASE \"${DB_NAME}\" FROM PUBLIC"
  fi
}

run_migrations() {
  # Worker vor Schemaänderungen anhalten; laufende Jobs werden ordnungsgemäß
  # beendet bzw. erneut eingeplant.
  if systemctl is-active --quiet nexora-worker.service; then
    log "Worker für die Migration anhalten"
    systemctl stop nexora-worker.service
  fi
  log "Datenbankmigrationen ausführen"
  (cd "$DATA_DIR" && runuser -u "$SERVICE_USER" -- env NEXORA_CONFIG_FILE="$CONFIG_FILE" \
    "${TARGET}/venv/bin/nexora-manage" migrate)
}

grant_worker_privileges() {
  # Der Worker darf Daten lesen und schreiben, aber das Schema nicht ändern.
  log "Datenbankrechte für den Worker setzen"
  runuser -u postgres -- psql -v ON_ERROR_STOP=1 -q -d "$DB_NAME" <<SQL
GRANT CONNECT ON DATABASE "${DB_NAME}" TO "${WORKER_USER}";
GRANT USAGE ON SCHEMA public TO "${WORKER_USER}";
GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "${WORKER_USER}";
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "${WORKER_USER}";
ALTER DEFAULT PRIVILEGES FOR ROLE "${SERVICE_USER}" IN SCHEMA public
  GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO "${WORKER_USER}";
ALTER DEFAULT PRIVILEGES FOR ROLE "${SERVICE_USER}" IN SCHEMA public
  GRANT USAGE, SELECT ON SEQUENCES TO "${WORKER_USER}";
SQL
}

bootstrap_admin() {
  log "Ersten Administrator anlegen (falls noch keine Benutzer existieren)"
  ADMIN_OUTPUT="$(cd "$DATA_DIR" && runuser -u "$SERVICE_USER" -- env NEXORA_CONFIG_FILE="$CONFIG_FILE" \
    "${TARGET}/venv/bin/nexora-manage" create-admin --username admin --if-no-users)"
}

activate_release() {
  log "Version ${VERSION} aktivieren"
  ln -sfn "releases/$(basename "$TARGET")" "${PREFIX}/current.new"
  mv -Tf "${PREFIX}/current.new" "${PREFIX}/current"
  ACTIVATED=1
}

start_unit() {
  local unit="$1"
  if systemctl restart "$unit"; then
    return 0
  fi
  if systemctl show -p ExecMainStatus --value "$unit" | grep -qx 226; then
    warn "${unit} scheitert an fehlenden Namespace-Rechten (LXC ohne Nesting)."
    warn "Installiere Kompatibilitäts-Drop-in mit reduzierter Härtung."
    install -d -m 0755 "${UNIT_DIR}/${unit}.d"
    install -m 0644 "${SCRIPT_DIR}/deploy/systemd/lxc-compat.conf" "${UNIT_DIR}/${unit}.d/lxc-compat.conf"
    systemctl daemon-reload
    systemctl restart "$unit" && return 0
  fi
  journalctl -u "$unit" -n 30 --no-pager >&2 || true
  die "${unit} konnte nicht gestartet werden."
}

install_service() {
  log "systemd-Dienste einrichten"
  local unit
  for unit in "${UNITS[@]}"; do
    install -o root -g root -m 0644 "${SCRIPT_DIR}/deploy/systemd/${unit}" "${UNIT_DIR}/${unit}"
  done
  systemctl daemon-reload
  for unit in "${UNITS[@]}"; do
    systemctl enable "$unit" >/dev/null
    start_unit "$unit"
  done
}

wait_for_api() {
  log "Auf die API warten"
  local _
  for _ in $(seq 1 30); do
    if curl -fsS --max-time 2 http://127.0.0.1:8100/api/v1/health >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  journalctl -u nexora-api.service -n 30 --no-pager >&2 || true
  die "Die API antwortet nicht (http://127.0.0.1:8100/api/v1/health)."
}

configure_caddy() {
  log "Caddy konfigurieren"
  local sites="https://${HOSTNAME_ARG}"
  [[ -n "$ADDRESS_ARG" ]] && sites+=", https://${ADDRESS_ARG}"
  local rendered
  rendered="$(mktemp)"
  sed "s|@@SITE_ADDRESSES@@|${sites}|" "${SCRIPT_DIR}/deploy/caddy/Caddyfile.template" >"$rendered"
  caddy validate --adapter caddyfile --config "$rendered" >/dev/null 2>&1 \
    || { rm -f "$rendered"; die "Erzeugte Caddy-Konfiguration ist ungültig."; }
  if [[ -f "$CADDYFILE" ]] && ! head -n1 "$CADDYFILE" | grep -q "^${MANAGED_MARKER}"; then
    local backup
    backup="${CADDYFILE}.vor-nexora.$(date +%Y%m%d%H%M%S)"
    cp -a "$CADDYFILE" "$backup"
    warn "Vorhandene Caddy-Konfiguration gesichert: ${backup}"
  fi
  install -o root -g root -m 0644 "$rendered" "$CADDYFILE"
  rm -f "$rendered"
  systemctl enable caddy >/dev/null
  if systemctl is-active --quiet caddy; then systemctl reload caddy; else systemctl start caddy; fi
}

verify_tls() {
  log "HTTPS über Caddy prüfen"
  local _
  for _ in $(seq 1 30); do
    [[ -f "$CADDY_ROOT_CA" ]] && break
    # Das erste Zertifikat entsteht beim ersten Aufruf bzw. kurz nach dem Start.
    curl -sk --max-time 2 --resolve "${HOSTNAME_ARG}:443:127.0.0.1" \
      "https://${HOSTNAME_ARG}/" >/dev/null 2>&1 || true
    sleep 1
  done
  [[ -f "$CADDY_ROOT_CA" ]] || die "Caddy hat keine interne CA erzeugt (${CADDY_ROOT_CA})."
  install -o root -g root -m 0644 "$CADDY_ROOT_CA" "$PUBLIC_CA"
  curl -fsS --max-time 5 --cacert "$PUBLIC_CA" --resolve "${HOSTNAME_ARG}:443:127.0.0.1" \
    "https://${HOSTNAME_ARG}/api/v1/health" >/dev/null \
    || die "HTTPS-Prüfung über Caddy fehlgeschlagen."
}

cleanup_old_releases() {
  # Aktuelle und die zwei vorherigen Versionen für ein Rollback behalten.
  local current
  current="$(readlink -f "${PREFIX}/current")"
  find "${PREFIX}/releases" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' \
    | sort -rn | awk 'NR>3 {print $2}' | while read -r dir; do
      [[ "$(readlink -f "$dir")" == "$current" ]] && continue
      log "Alte Version entfernen: $dir"
      rm -rf -- "$dir"
    done
}

main() {
  parse_args "$@"
  check_system
  check_release
  install_packages
  create_user_and_dirs
  create_master_key
  install_release
  write_config
  setup_database
  run_migrations
  grant_worker_privileges
  bootstrap_admin
  activate_release
  install_service
  wait_for_api
  configure_caddy
  verify_tls
  cleanup_old_releases

  log "Nexora ${VERSION} ist installiert."
  printf '\n  Adresse:          https://%s/\n' "$HOSTNAME_ARG"
  [[ -n "$ADDRESS_ARG" ]] && printf '                    https://%s/\n' "$ADDRESS_ARG"
  printf '  Root-Zertifikat:  %s\n' "$PUBLIC_CA"
  printf '                    (auf den Clients als vertrauenswürdige CA importieren)\n'
  printf '  Konfiguration:    %s\n' "$CONFIG_FILE"
  printf '  Logs:             journalctl -u nexora-api -u nexora-worker\n\n'
  if [[ "$ADMIN_OUTPUT" == *Startpasswort* ]]; then
    printf '%s\n\n' "$ADMIN_OUTPUT"
  fi
  if ((MASTER_KEY_CREATED)); then
    warn "Neuer Master-Schlüssel: ${MASTER_KEY}"
    warn "Bitte getrennt von Datenbank-Backups sichern. Ohne ihn sind gespeicherte"
    warn "Geheimnisse (z. B. Zwei-Faktor-Schlüssel) nach einer Wiederherstellung unlesbar."
  fi
}

main "$@"
