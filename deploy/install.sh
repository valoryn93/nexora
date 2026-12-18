#!/usr/bin/env bash
# Nexora – Installation und Aktualisierung auf Debian 13 (amd64)
#
# Aufruf aus dem entpackten Release-Verzeichnis:
#   sudo ./install.sh
#
# Hostname und IP-Adresse werden abgefragt. Bei einer Aktualisierung schlägt das
# Skript die bisherigen Werte vor; Enter übernimmt sie. Für automatisierte Läufe
# gibt es --yes sowie --hostname/--address (siehe --help).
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
readonly UPDATE_STATE_DIR="/var/lib/nexora-update"
readonly SERVICE_USER="nexora-api"
readonly WORKER_USER="nexora-worker"
readonly UNITS=(nexora-api.service nexora-worker.service)
readonly SECRETS_GROUP="nexora-secrets"
readonly SECRETS_DIR="${CONFIG_DIR}/secrets"
readonly MASTER_KEY="${SECRETS_DIR}/master.key"
readonly DB_NAME="nexora"
readonly UNIT_DIR="/etc/systemd/system"
# NEXORA_INSTALL_ROOT ist nur für die automatischen Tests gedacht (leer im Betrieb).
readonly CADDYFILE="${NEXORA_INSTALL_ROOT:-}/etc/caddy/Caddyfile"
readonly CADDY_ROOT_CA="/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt"
readonly PUBLIC_CA="${CONFIG_DIR}/ca-root.crt"
readonly INSTALL_CONF="${NEXORA_INSTALL_ROOT:-}${CONFIG_DIR}/install.conf"
readonly MANAGED_MARKER="# Verwaltet von Nexora"
readonly MIN_FREE_MB=1024
readonly APT_PACKAGES=(postgresql python3 python3-venv caddy curl ca-certificates fonts-dejavu-core)

HOSTNAME_ARG=""
ADDRESS_ARG=""
ADDRESS_SET=0       # --address oder --no-address angegeben
ASSUME_YES=0        # --yes: nicht nachfragen
INPUT_FD=0          # Eingabe für Rückfragen (Terminal, sonst stdin)
HAVE_TTY=0
NEXORA_HOSTNAME=""  # endgültige Werte
NEXORA_ADDRESS=""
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
Verwendung: sudo ./install.sh [Optionen]

Ohne Optionen fragt das Skript Hostname und IP-Adresse ab. Bei einer
Aktualisierung werden die bisherigen Werte vorgeschlagen.

  --hostname NAME   Hostname vorgeben (keine Rückfrage)
  --address IP      IP-Adresse vorgeben (keine Rückfrage)
  --no-address      Nexora nur per Hostname erreichbar machen
  -y, --yes         ohne Rückfragen: bisherige bzw. erkannte Werte verwenden
  -h, --help        diese Hilfe
USAGE
}

parse_args() {
  while (($#)); do
    case "$1" in
      --hostname)   HOSTNAME_ARG="${2:-}"; shift 2 ;;
      --address)    ADDRESS_ARG="${2:-}"; ADDRESS_SET=1; shift 2 ;;
      --no-address) ADDRESS_ARG=""; ADDRESS_SET=1; shift ;;
      -y|--yes)     ASSUME_YES=1; shift ;;
      -h|--help)    usage; exit 0 ;;
      *) usage; die "Unbekannte Option: $1" ;;
    esac
  done
  if [[ -n "$HOSTNAME_ARG" ]] && ! valid_hostname "$HOSTNAME_ARG"; then
    die "Ungültiger Hostname: $HOSTNAME_ARG"
  fi
  if [[ -n "$ADDRESS_ARG" ]] && ! valid_ipv4 "$ADDRESS_ARG"; then
    die "Ungültige IPv4-Adresse: $ADDRESS_ARG"
  fi
}

# ------------------------------------------------------------------ Eingaben prüfen

valid_hostname() {
  # Nur Buchstaben, Ziffern, Bindestrich und Punkt – verhindert zugleich das
  # Einschleusen von Caddyfile-Syntax.
  local name="$1"
  ((${#name} <= 253)) || return 1
  [[ "$name" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$ ]]
}

valid_ipv4() {
  local address="$1" octet
  [[ "$address" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || return 1
  local -a octets
  IFS=. read -r -a octets <<<"$address"
  for octet in "${octets[@]}"; do
    [[ "$octet" =~ ^(0|[1-9][0-9]*)$ ]] || return 1
    ((octet <= 255)) || return 1
  done
}

# ------------------------------------------------------------------ Rückfragen

open_input() {
  # Rückfragen über das Terminal, auch wenn stdin umgeleitet ist.
  # NEXORA_INSTALL_STDIN=1 (nur Tests): Antworten von stdin lesen.
  if [[ "${NEXORA_INSTALL_STDIN:-0}" == "1" ]]; then
    INPUT_FD=0
    HAVE_TTY=1
  elif { exec 3</dev/tty; } 2>/dev/null; then
    INPUT_FD=3
    HAVE_TTY=1
  elif [[ -t 0 ]]; then
    INPUT_FD=0
    HAVE_TTY=1
  else
    INPUT_FD=0
    HAVE_TTY=0
  fi
}

# ask "Frage" "Vorschlag" → Antwort in REPLY (Enter übernimmt den Vorschlag)
ask() {
  local question="$1" default="${2:-}" answer=""
  if [[ -n "$default" ]]; then
    printf '%s [%s]: ' "$question" "$default" >&2
  else
    printf '%s: ' "$question" >&2
  fi
  if ! IFS= read -r -u "$INPUT_FD" answer; then
    printf '\n' >&2
    die "Keine Eingabe möglich (Abbruch)."
  fi
  answer="${answer#"${answer%%[![:space:]]*}"}"
  answer="${answer%"${answer##*[![:space:]]}"}"
  REPLY="${answer:-$default}"
}

# ask_yes_no "Frage" J|N → Rückgabewert 0 für Ja
ask_yes_no() {
  local question="$1" default="${2:-J}" hint
  [[ "$default" == "J" ]] && hint="J/n" || hint="j/N"
  while true; do
    printf '%s [%s]: ' "$question" "$hint" >&2
    local answer=""
    if ! IFS= read -r -u "$INPUT_FD" answer; then
      printf '\n' >&2
      die "Keine Eingabe möglich (Abbruch)."
    fi
    answer="${answer:-$default}"
    case "${answer,,}" in
      j|ja|y|yes) return 0 ;;
      n|nein|no)  return 1 ;;
      *) printf 'Bitte j oder n eingeben.\n' >&2 ;;
    esac
  done
}

ask_hostname() {
  local default="$1"
  while true; do
    ask "Hostname, unter dem Nexora erreichbar ist" "$default"
    if valid_hostname "$REPLY"; then
      return 0
    fi
    printf 'Ungültiger Hostname. Erlaubt: Buchstaben, Ziffern, Bindestrich, Punkt (z. B. nexora.lan).\n' >&2
  done
}

# Leere Eingabe oder "-" bedeutet: keine IP-Adresse.
ask_address() {
  local default="$1"
  while true; do
    ask "IP-Adresse (leer oder - für keine)" "$default"
    if [[ -z "$REPLY" || "$REPLY" == "-" ]]; then
      REPLY=""
      return 0
    fi
    if valid_ipv4 "$REPLY"; then
      return 0
    fi
    printf 'Ungültige IPv4-Adresse (z. B. 192.168.10.40).\n' >&2
  done
}

# ------------------------------------------------------------------ Vorschläge

detect_hostname() {
  local name
  name="$(hostname -f 2>/dev/null || true)"
  valid_hostname "$name" || name="$(hostname 2>/dev/null || true)"
  valid_hostname "$name" && printf '%s' "$name"
}

detect_address() {
  local address
  address="$(ip -4 route get 1.1.1.1 2>/dev/null \
    | awk '{for (i = 1; i < NF; i++) if ($i == "src") { print $(i + 1); exit }}')"
  if ! valid_ipv4 "${address:-}"; then
    address="$(hostname -I 2>/dev/null | awk '{print $1}')"
  fi
  valid_ipv4 "${address:-}" && printf '%s' "$address"
}

# Bisherige Werte: aus install.conf, sonst aus einer von Nexora verwalteten
# Caddy-Konfiguration (Installationen vor 0.3.1). Setzt PREV_HOSTNAME, PREV_ADDRESS
# und PREV_FOUND.
load_previous() {
  PREV_HOSTNAME=""
  PREV_ADDRESS=""
  PREV_FOUND=0
  if [[ -f "$INSTALL_CONF" ]]; then
    local key value
    while IFS='=' read -r key value; do
      case "$key" in
        HOSTNAME) valid_hostname "$value" && PREV_HOSTNAME="$value" ;;
        ADDRESS)  [[ -z "$value" ]] || { valid_ipv4 "$value" && PREV_ADDRESS="$value"; } ;;
      esac
    done <"$INSTALL_CONF"
    [[ -n "$PREV_HOSTNAME" ]] && PREV_FOUND=1
    return 0
  fi
  if [[ -f "$CADDYFILE" ]] && head -n1 "$CADDYFILE" | grep -q "^${MANAGED_MARKER}"; then
    local line site
    line="$(grep -m1 -E '^https://[^ ]+.*\{$' "$CADDYFILE" || true)"
    for site in ${line//,/ }; do
      site="${site#https://}"
      [[ "$site" == "{" || -z "$site" ]] && continue
      if valid_ipv4 "$site"; then
        PREV_ADDRESS="$site"
      elif valid_hostname "$site" && [[ -z "$PREV_HOSTNAME" ]]; then
        PREV_HOSTNAME="$site"
      fi
    done
    [[ -n "$PREV_HOSTNAME" ]] && PREV_FOUND=1
  fi
  return 0
}

configure_access() {
  load_previous
  open_input
  local interactive=1
  if ((ASSUME_YES)) || ((HAVE_TTY == 0)); then
    interactive=0
  fi

  # Hostname
  if [[ -n "$HOSTNAME_ARG" ]]; then
    NEXORA_HOSTNAME="$HOSTNAME_ARG"
  elif ((PREV_FOUND)); then
    if ((interactive == 0)) || ask_yes_no "Hostname '${PREV_HOSTNAME}' beibehalten?" J; then
      NEXORA_HOSTNAME="$PREV_HOSTNAME"
    else
      ask_hostname ""
      NEXORA_HOSTNAME="$REPLY"
    fi
  else
    local suggestion
    suggestion="$(detect_hostname || true)"
    if ((interactive)); then
      ask_hostname "$suggestion"
      NEXORA_HOSTNAME="$REPLY"
    else
      [[ -n "$suggestion" ]] || die "Kein Hostname erkannt. Bitte --hostname angeben."
      NEXORA_HOSTNAME="$suggestion"
    fi
  fi

  # IP-Adresse
  if ((ADDRESS_SET)); then
    NEXORA_ADDRESS="$ADDRESS_ARG"
  elif ((PREV_FOUND)) && [[ -n "$PREV_ADDRESS" ]]; then
    if ((interactive == 0)) || ask_yes_no "IP-Adresse '${PREV_ADDRESS}' beibehalten?" J; then
      NEXORA_ADDRESS="$PREV_ADDRESS"
    else
      ask_address "$(detect_address || true)"
      NEXORA_ADDRESS="$REPLY"
    fi
  elif ((PREV_FOUND)); then
    # Bisher ohne IP-Adresse installiert
    if ((interactive)) && ask_yes_no "Nexora zusätzlich per IP-Adresse erreichbar machen?" N; then
      ask_address "$(detect_address || true)"
      NEXORA_ADDRESS="$REPLY"
    fi
  else
    local suggestion
    suggestion="$(detect_address || true)"
    if ((interactive)); then
      ask_address "$suggestion"
      NEXORA_ADDRESS="$REPLY"
    else
      NEXORA_ADDRESS="$suggestion"
    fi
  fi

  printf '\n  Hostname:    %s\n  IP-Adresse:  %s\n  Version:     %s\n\n' \
    "$NEXORA_HOSTNAME" "${NEXORA_ADDRESS:-(keine)}" "$VERSION" >&2
  if ((interactive)) && ! ask_yes_no "Installation mit diesen Werten starten?" J; then
    die "Abgebrochen; es wurde nichts geändert."
  fi
}

save_access() {
  local tmp
  tmp="$(mktemp "${CONFIG_DIR}/.install.conf.XXXXXX")"
  {
    printf '# Verwaltet von Nexora (install.sh) – Werte der letzten Installation\n'
    printf 'HOSTNAME=%s\n' "$NEXORA_HOSTNAME"
    printf 'ADDRESS=%s\n' "$NEXORA_ADDRESS"
  } >"$tmp"
  chmod 0644 "$tmp"
  mv -f "$tmp" "$INSTALL_CONF"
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
  # 0711: der Worker darf hindurch (zu den Berichten), aber nichts auflisten
  install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0711 "$DATA_DIR"
  # 2770: Worker schreibt, die API (Gruppe) liest und darf Berichte löschen
  install -d -o "$WORKER_USER" -g "$SERVICE_USER" -m 2770 "${DATA_DIR}/reports"
  install -d -o root -g root -m 0700 /var/backups/nexora
  # Updates: Aufträge legt die API ab; Status und Protokoll schreibt nur der Root-Updater
  install -d -o "$SERVICE_USER" -g "$SERVICE_USER" -m 0700 "${DATA_DIR}/update-request"
  install -d -o root -g root -m 0755 "$UPDATE_STATE_DIR"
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
  install -d -m 0755 "${TARGET}/deploy"
  install -m 0755 "${SCRIPT_DIR}/deploy/backup.sh" "${SCRIPT_DIR}/deploy/restore.sh" "${TARGET}/deploy/"
  if [[ -f "${SCRIPT_DIR}/docs/Nexora-Dokumentation.pdf" ]]; then
    install -d -m 0755 "${TARGET}/docs"
    install -m 0644 "${SCRIPT_DIR}/docs/Nexora-Dokumentation.pdf" "${TARGET}/docs/"
  fi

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

install_cli_wrapper() {
  # Bequemer Aufruf: "sudo nexora-manage <befehl>" läuft als Dienstbenutzer
  log "Befehl nexora-manage einrichten"
  local tmp
  tmp="$(mktemp)"
  cat >"$tmp" <<WRAPPER
#!/bin/sh
# Von install.sh angelegt: ruft nexora-manage als Dienstbenutzer auf.
set -eu
if [ "\$(id -u)" -ne 0 ]; then
  echo "Bitte mit sudo bzw. als root aufrufen." >&2
  exit 1
fi
cd ${DATA_DIR}
exec runuser -u ${SERVICE_USER} -- env NEXORA_CONFIG_FILE=${CONFIG_FILE} \\
  ${PREFIX}/current/venv/bin/nexora-manage "\$@"
WRAPPER
  install -o root -g root -m 0755 "$tmp" "${NEXORA_INSTALL_ROOT:-}/usr/local/sbin/nexora-manage"
  rm -f "$tmp"
  # Sicherung und Wiederherstellung immer aus der aktiven Version
  ln -sfn "${PREFIX}/current/deploy/backup.sh" "${NEXORA_INSTALL_ROOT:-}/usr/local/sbin/nexora-backup"
  ln -sfn "${PREFIX}/current/deploy/restore.sh" "${NEXORA_INSTALL_ROOT:-}/usr/local/sbin/nexora-restore"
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
  # Tägliche Sicherung: Timer wird installiert, aber nur auf Wunsch aktiviert.
  # Updater: nexora-update.path wartet auf Aufträge der Oberfläche.
  local extra
  for extra in nexora-backup.service nexora-backup.timer nexora-update.service nexora-update.path; do
    install -o root -g root -m 0644 "${SCRIPT_DIR}/deploy/systemd/${extra}" "${UNIT_DIR}/${extra}"
  done
  systemctl daemon-reload
  # Läuft gerade ein Update, startet nexora-update.service dieses Skript; die Path-Unit
  # wird nur aktiviert, nicht neu gestartet.
  systemctl enable nexora-update.path >/dev/null
  systemctl start nexora-update.path || warn "nexora-update.path konnte nicht starten."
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
  local sites="https://${NEXORA_HOSTNAME}"
  [[ -n "$NEXORA_ADDRESS" ]] && sites+=", https://${NEXORA_ADDRESS}"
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
    curl -sk --max-time 2 --resolve "${NEXORA_HOSTNAME}:443:127.0.0.1" \
      "https://${NEXORA_HOSTNAME}/" >/dev/null 2>&1 || true
    sleep 1
  done
  [[ -f "$CADDY_ROOT_CA" ]] || die "Caddy hat keine interne CA erzeugt (${CADDY_ROOT_CA})."
  install -o root -g root -m 0644 "$CADDY_ROOT_CA" "$PUBLIC_CA"
  curl -fsS --max-time 5 --cacert "$PUBLIC_CA" --resolve "${NEXORA_HOSTNAME}:443:127.0.0.1" \
    "https://${NEXORA_HOSTNAME}/api/v1/health" >/dev/null \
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
  configure_access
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
  install_cli_wrapper
  install_service
  wait_for_api
  configure_caddy
  verify_tls
  save_access
  cleanup_old_releases

  log "Nexora ${VERSION} ist installiert."
  printf '\n  Adresse:          https://%s/\n' "$NEXORA_HOSTNAME"
  [[ -n "$NEXORA_ADDRESS" ]] && printf '                    https://%s/\n' "$NEXORA_ADDRESS"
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

# Beim Einbinden (Tests) nur Funktionen definieren, nichts ausführen.
if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
  main "$@"
fi
