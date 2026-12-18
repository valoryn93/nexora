#!/usr/bin/env bash
# Nexora – Bootstrap für eine Blanko-Installation in einem frischen Debian-13-LXC
#
# Lädt das neueste Release (oder eine bestimmte Version) von GitHub, prüft die
# SHA-256-Prüfsumme, schlägt Hostname (inkl. DNS-Suffix) und IP-Adresse des
# Containers vor und startet danach install.sh. Beides wird bestätigt, bevor
# etwas installiert wird.
#
# Öffentliches Repository:
#   curl -fsSL https://raw.githubusercontent.com/valoryn93/nexora/main/deploy/get-nexora.sh | sudo bash
#
# Privates Repository (GitHub-Token mit Leserecht, siehe unten):
#   export NEXORA_GITHUB_TOKEN=...   # oder bei der Rückfrage hidden eintippen
#
# Umgebungsvariablen (alle optional):
#   NEXORA_REPO          Repository, Standard valoryn93/nexora
#   NEXORA_VERSION       z. B. 1.2.0; Standard: neuestes Release
#   NEXORA_GITHUB_TOKEN  Fine-grained Token, nur dieses Repo, "Contents: Read-only"
#   NEXORA_HOSTNAME      Vorschlagswert für den Hostnamen
#   NEXORA_ADDRESS       Vorschlagswert für die IP-Adresse
#
# Weitere Argumente gehen unverändert an install.sh (z. B. --no-address).
# Der Token wird nur für die Downloads verwendet und nirgends gespeichert.

set -Eeuo pipefail
umask 077

readonly REPO="${NEXORA_REPO:-valoryn93/nexora}"
readonly WANT_VERSION="${NEXORA_VERSION:-}"
readonly API="https://api.github.com/repos/${REPO}"

TMP=""
HAVE_TTY=0
AUTH=()

log() { printf '\n==> %s\n' "$*" >&2; }
die() { printf 'Fehler: %s\n' "$*" >&2; exit 1; }

cleanup() {
  [[ -n "$TMP" && -d "$TMP" ]] && rm -rf "$TMP"
  return 0
}
trap cleanup EXIT
trap 'die "Abbruch in Zeile ${LINENO}."' ERR

# ------------------------------------------------------------------ Eingaben

valid_hostname() {
  local name="$1"
  ((${#name} <= 253)) || return 1
  [[ "$name" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$ ]]
}

valid_ipv4() {
  local address="$1" octet
  local -a octets
  [[ "$address" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || return 1
  IFS=. read -r -a octets <<<"$address"
  for octet in "${octets[@]}"; do
    [[ "$octet" =~ ^(0|[1-9][0-9]*)$ ]] || return 1
    ((octet <= 255)) || return 1
  done
}

# Hostname samt DNS-Suffix: hostname -f, sonst Kurzname + Suffix aus dnsdomainname
# bzw. "search"/"domain" in /etc/resolv.conf (so liefert ein DHCP-LXC das Suffix).
detect_hostname() {
  local short fqdn domain
  short="$(hostname -s 2>/dev/null || true)"
  fqdn="$(hostname -f 2>/dev/null || true)"
  if [[ "$fqdn" == *.* ]] && valid_hostname "$fqdn"; then
    printf '%s' "$fqdn"
    return 0
  fi
  domain="$(dnsdomainname 2>/dev/null || true)"
  if [[ -z "$domain" && -r /etc/resolv.conf ]]; then
    domain="$(awk '$1 == "search" || $1 == "domain" {print $2; exit}' /etc/resolv.conf)"
  fi
  if [[ -n "$short" && -n "$domain" && "$domain" != "." ]] && valid_hostname "${short}.${domain}"; then
    printf '%s.%s' "$short" "$domain"
  elif [[ -n "$short" ]] && valid_hostname "$short"; then
    printf '%s' "$short"
  fi
}

detect_address() {
  local address
  address="$(ip -4 route get 1.1.1.1 2>/dev/null \
    | awk '{for (i = 1; i < NF; i++) if ($i == "src") {print $(i + 1); exit}}' || true)"
  if ! valid_ipv4 "${address:-}"; then
    address="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
  fi
  valid_ipv4 "${address:-}" && printf '%s' "$address"
  return 0
}

# ask "Frage" "Vorschlag" → REPLY; Enter übernimmt den Vorschlag.
ask() {
  local question="$1" default="${2:-}" answer=""
  if [[ -n "$default" ]]; then
    printf '%s [%s]: ' "$question" "$default" >/dev/tty
  else
    printf '%s: ' "$question" >/dev/tty
  fi
  IFS= read -r answer </dev/tty || die "Keine Eingabe möglich."
  answer="${answer#"${answer%%[![:space:]]*}"}"
  answer="${answer%"${answer##*[![:space:]]}"}"
  REPLY="${answer:-$default}"
}

# ------------------------------------------------------------------ GitHub

# Token nur über eine Header-Datei (nicht in der Prozessliste sichtbar).
set_token() {
  local token="$1"
  # Nur druckbare Zeichen ohne Leerraum: verhindert das Einschleusen weiterer Header.
  [[ "$token" =~ ^[A-Za-z0-9_.~+/=-]{8,512}$ ]] || die "Der Token hat ein ungültiges Format."
  printf 'Authorization: Bearer %s\n' "$token" >"${TMP}/auth"
  AUTH=(-H "@${TMP}/auth")
}

# fetch_json URL ZIEL → HTTP-Status auf stdout
fetch_json() {
  curl -sS --retry 3 --connect-timeout 15 -o "$2" -w '%{http_code}' \
    -H 'Accept: application/vnd.github+json' -H 'X-GitHub-Api-Version: 2022-11-28' \
    "${AUTH[@]}" "$1"
}

load_release() {
  local url status
  if [[ -n "$WANT_VERSION" ]]; then
    [[ "$WANT_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "NEXORA_VERSION muss wie 1.2.0 aussehen."
    url="${API}/releases/tags/v${WANT_VERSION}"
  else
    url="${API}/releases/latest"
  fi

  status="$(fetch_json "$url" "${TMP}/release.json")"
  if [[ "$status" == "404" || "$status" == "401" ]] && ((${#AUTH[@]} == 0)); then
    # Ohne Anmeldung nicht sichtbar: Repository ist privat (GitHub meldet dann 404).
    ((HAVE_TTY)) || die "Release nicht gefunden. Bei privatem Repository NEXORA_GITHUB_TOKEN setzen."
    printf '\nDas Release ist ohne Anmeldung nicht abrufbar (privates Repository?).\n' >&2
    printf 'Benötigt wird ein Fine-grained Token nur für %s mit "Contents: Read-only".\n' "$REPO" >&2
    local token=""
    printf 'GitHub-Token (Eingabe bleibt unsichtbar): ' >/dev/tty
    IFS= read -rs token </dev/tty || die "Keine Eingabe möglich."
    printf '\n' >/dev/tty
    [[ -n "$token" ]] || die "Kein Token eingegeben."
    set_token "$token"
    status="$(fetch_json "$url" "${TMP}/release.json")"
  fi
  case "$status" in
    200) ;;
    401) die "GitHub lehnt den Token ab (abgelaufen oder falsch)." ;;
    403) die "GitHub verweigert den Zugriff (Rate-Limit oder fehlende Rechte)." ;;
    404) die "Release nicht gefunden – oder der Token hat keinen Zugriff auf ${REPO}." ;;
    *)   die "Unerwartete Antwort von GitHub (HTTP ${status})." ;;
  esac

  TAG="$(jq -er '.tag_name' "${TMP}/release.json")" || die "Antwort von GitHub unlesbar."
  [[ "$TAG" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || die "Unerwarteter Tag: ${TAG}"
  VERSION="${TAG#v}"
}

# download_asset NAME ZIEL
download_asset() {
  local name="$1" target="$2" id
  id="$(jq -er --arg n "$name" '.assets[] | select(.name == $n) | .id' "${TMP}/release.json")" \
    || die "Am Release ${TAG} fehlt die Datei ${name} (Release-Workflow noch nicht fertig?)."
  [[ "$id" =~ ^[0-9]+$ ]] || die "Ungültige Asset-ID."
  curl -fsSL --retry 3 --connect-timeout 15 \
    -H 'Accept: application/octet-stream' "${AUTH[@]}" \
    -o "$target" "${API}/releases/assets/${id}" || die "Download von ${name} fehlgeschlagen."
}

# ------------------------------------------------------------------ Ablauf

main() {
  ((EUID == 0)) || die "Bitte als root ausführen (sudo)."
  [[ "$(uname -m)" == "x86_64" ]] || die "Nur amd64 wird unterstützt (gefunden: $(uname -m))."
  if [[ -r /dev/tty ]] && { : </dev/tty; } 2>/dev/null; then HAVE_TTY=1; fi

  local missing=() tool
  for tool in curl jq tar sha256sum awk ip; do
    command -v "$tool" >/dev/null 2>&1 || missing+=("$tool")
  done
  if ((${#missing[@]})); then
    log "Hilfsprogramme nachinstallieren"
    command -v apt-get >/dev/null 2>&1 || die "apt-get fehlt – Debian 13 erforderlich."
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -qq
    apt-get install -y -qq curl ca-certificates jq tar coreutils gawk iproute2 >/dev/null
  fi

  TMP="$(mktemp -d)"
  [[ -n "${NEXORA_GITHUB_TOKEN:-}" ]] && set_token "$NEXORA_GITHUB_TOKEN"

  log "Release von ${REPO} abrufen"
  load_release
  printf 'Version: %s\n' "$VERSION" >&2

  log "Installationspaket laden und prüfen"
  local archive="nexora-${VERSION}.tar.gz"
  mkdir "${TMP}/dl"
  download_asset "$archive" "${TMP}/dl/${archive}"
  download_asset "${archive}.sha256" "${TMP}/dl/${archive}.sha256"
  (cd "${TMP}/dl" && sha256sum --check --strict "${archive}.sha256") \
    || die "Prüfsumme stimmt nicht – Paket wird nicht installiert."

  # Archiv vor dem Entpacken prüfen: nur Pfade unterhalb von nexora-VERSION/.
  if tar -tzf "${TMP}/dl/${archive}" | grep -qvE "^nexora-${VERSION//./\\.}(/|$)" \
    || tar -tzf "${TMP}/dl/${archive}" | grep -qE '(^|/)\.\.(/|$)'; then
    die "Das Archiv enthält unerwartete Pfade."
  fi
  mkdir "${TMP}/src"
  tar -xzf "${TMP}/dl/${archive}" -C "${TMP}/src" --no-same-owner
  local dir="${TMP}/src/nexora-${VERSION}"
  [[ -x "${dir}/install.sh" ]] || die "install.sh fehlt im Paket."

  # Bei einer vorhandenen Installation übernimmt install.sh die bisherigen Werte.
  local -a args=()
  if [[ ! -f /etc/nexora/install.conf ]]; then
    local host_default addr_default host addr
    host_default="${NEXORA_HOSTNAME:-$(detect_hostname || true)}"
    addr_default="${NEXORA_ADDRESS:-$(detect_address || true)}"
    if ((HAVE_TTY)); then
      log "Erreichbarkeit festlegen (Enter übernimmt den erkannten Wert)"
      while true; do
        ask "Hostname inkl. DNS-Suffix" "$host_default"
        host="$REPLY"
        valid_hostname "$host" && break
        printf 'Ungültiger Hostname (z. B. nexora.example.lan).\n' >/dev/tty
      done
      while true; do
        ask "IP-Adresse (- für keine)" "$addr_default"
        addr="$REPLY"
        [[ "$addr" == "-" || -z "$addr" ]] && { addr=""; break; }
        valid_ipv4 "$addr" && break
        printf 'Ungültige IPv4-Adresse.\n' >/dev/tty
      done
    else
      host="$host_default"
      addr="$addr_default"
      valid_hostname "$host" || die "Kein Hostname erkannt. NEXORA_HOSTNAME setzen."
      args+=(--yes)
    fi
    args+=(--hostname "$host")
    if [[ -n "$addr" ]]; then args+=(--address "$addr"); else args+=(--no-address); fi
  fi

  log "Installer starten (zeigt die Werte noch einmal und fragt nach)"
  # Kein exec: das Aufräumen des Temp-Verzeichnisses soll noch laufen.
  (cd "$dir" && ./install.sh "${args[@]}" "$@")
}

main "$@"
