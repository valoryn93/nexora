#!/usr/bin/env bash
# Testfälle laufen bewusst in Subshells und überschreiben Funktionen des Skripts.
# shellcheck disable=SC2030,SC2031,SC2317,SC2034,SC1091
# Tests für die Rückfragen von install.sh (Hostname, IP-Adresse, Bestätigung).
# Aufruf: bash deploy/tests/test_install_prompts.sh
set -uo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(mktemp -d)"
trap 'rm -rf "$ROOT"' EXIT
FAILURES=0
PASSED=0

# Ein Testfall läuft in einer eigenen Subshell mit frisch eingebundenem Skript.
# $1 Name, $2 Eingaben, $3 erwarteter Hostname, $4 erwartete Adresse, weitere: Argumente
run_case() {
  local name="$1" input="$2" want_host="$3" want_addr="$4"
  shift 4
  local output
  output="$(
    export NEXORA_INSTALL_ROOT="$ROOT" NEXORA_INSTALL_STDIN=1
    # shellcheck source=../install.sh
    source "${HERE}/../install.sh"
    set +e
    trap - ERR
    detect_hostname() { printf 'erkannt.lan'; }
    detect_address() { printf '192.168.10.40'; }
    VERSION="9.9.9"
    parse_args "$@"
    configure_access <<<"$input" 2>/dev/null
    printf '%s|%s' "$NEXORA_HOSTNAME" "$NEXORA_ADDRESS"
  )"
  local status=$?
  if [[ "$want_host" == "ABBRUCH" ]]; then
    if ((status != 0)); then PASSED=$((PASSED + 1)); else
      printf 'FEHLER %s: Abbruch erwartet, erhalten %s\n' "$name" "$output"; FAILURES=$((FAILURES + 1)); fi
    return
  fi
  if [[ "$output" == "${want_host}|${want_addr}" ]]; then
    PASSED=$((PASSED + 1))
  else
    printf 'FEHLER %s: erwartet %s|%s, erhalten %s (Status %s)\n' \
      "$name" "$want_host" "$want_addr" "$output" "$status"
    FAILURES=$((FAILURES + 1))
  fi
}

reset_root() {
  rm -rf "${ROOT:?}"/*
  mkdir -p "$ROOT/etc/nexora" "$ROOT/etc/caddy"
}

# --- Erstinstallation
reset_root
run_case "Erstinstallation: Vorschläge übernehmen" $'\n\n\n' "erkannt.lan" "192.168.10.40"
run_case "Erstinstallation: eigene Werte, keine IP" $'nexora.home.lan\n-\nj\n' "nexora.home.lan" ""
run_case "Erstinstallation: ungültige Eingaben werden wiederholt" \
  $'kein host!\nnexora.lan\n300.1.1.1\n10.0.0.5\n\n' "nexora.lan" "10.0.0.5"
run_case "Erstinstallation: Abbruch bei Bestätigung" $'\n\nn\n' "ABBRUCH" ""
run_case "Erstinstallation: Eingabeende bricht ab" '' "ABBRUCH" ""

# --- Aktualisierung mit install.conf
reset_root
printf 'HOSTNAME=nexora.lan\nADDRESS=192.168.10.30\n' >"$ROOT/etc/nexora/install.conf"
run_case "Update: beide Werte behalten (Enter)" $'\n\n\n' "nexora.lan" "192.168.10.30"
run_case "Update: beide Werte behalten (j)" $'j\nja\nJ\n' "nexora.lan" "192.168.10.30"
run_case "Update: beide Werte ändern" $'n\nneu.lan\nn\n10.0.0.7\n\n' "neu.lan" "10.0.0.7"
run_case "Update: IP entfernen" $'\nn\n-\n\n' "nexora.lan" ""
run_case "Update: ungültige Ja/Nein-Antwort wird wiederholt" $'vielleicht\nj\nj\n\n' "nexora.lan" "192.168.10.30"
run_case "Update: --yes ohne Rückfragen" '' "nexora.lan" "192.168.10.30" --yes
run_case "Update: --hostname überschreibt" $'\n\n' "anders.lan" "192.168.10.30" --hostname anders.lan

reset_root
printf 'HOSTNAME=nexora.lan\nADDRESS=\n' >"$ROOT/etc/nexora/install.conf"
run_case "Update ohne IP: keine IP hinzufügen" $'\n\n\n' "nexora.lan" ""
run_case "Update ohne IP: IP hinzufügen" $'\nj\n\n\n' "nexora.lan" "192.168.10.40"

# --- Aktualisierung von 0.3.0 (Werte aus der Caddy-Konfiguration)
reset_root
cat >"$ROOT/etc/caddy/Caddyfile" <<'CADDY'
# Verwaltet von Nexora – wird bei Installation und Update überschrieben.
{
	admin localhost:2019
}

https://nexora.lan, https://192.168.10.30 {
	tls internal
}
CADDY
run_case "Update 0.3.0: Werte aus Caddyfile" $'\n\n\n' "nexora.lan" "192.168.10.30"

# Fremde Caddy-Konfiguration wird nicht ausgewertet
reset_root
printf 'https://fremd.lan {\n}\n' >"$ROOT/etc/caddy/Caddyfile"
run_case "Fremde Caddyfile ignoriert" $'\n\n\n' "erkannt.lan" "192.168.10.40"

# Manipulierte install.conf: ungültige Werte werden verworfen
reset_root
printf 'HOSTNAME=bad host; rm -rf /\nADDRESS=1.2.3.999\n' >"$ROOT/etc/nexora/install.conf"
run_case "Ungültige install.conf verworfen" $'\n\n\n' "erkannt.lan" "192.168.10.40"

# --- Prüffunktionen
if (
  export NEXORA_INSTALL_ROOT="$ROOT"
  # shellcheck source=../install.sh
  source "${HERE}/../install.sh"
  fails=0
  for good in 192.168.10.1 10.0.0.0 255.255.255.255; do valid_ipv4 "$good" || { echo "IP $good"; fails=1; }; done
  for bad in 256.1.1.1 01.2.3.4 1.2.3 a.b.c.d "1.2.3.4 " ""; do valid_ipv4 "$bad" && { echo "IP '$bad'"; fails=1; }; done
  for good in nexora nexora.lan a-b.c1.de; do valid_hostname "$good" || { echo "Host $good"; fails=1; }; done
  for bad in "-a.lan" "a..lan" "a_b.lan" "host{x}" "" "x\$(id)"; do valid_hostname "$bad" && { echo "Host '$bad'"; fails=1; }; done
  exit "$fails"
); then
  PASSED=$((PASSED + 1))
else
  echo "FEHLER Prüffunktionen"
  FAILURES=$((FAILURES + 1))
fi

printf '%d Tests bestanden, %d fehlgeschlagen\n' "$PASSED" "$FAILURES"
((FAILURES == 0))
