#!/usr/bin/env bash
# Tests für update.sh: Erfolg, fehlgeschlagene Installation, ausbleibende API, falsche Version.
# Installer, Sicherung, Wiederherstellung und nexora-manage werden durch Attrappen ersetzt;
# geprüft werden Ablauf, Rollback des Symlinks und Aufruf der Wiederherstellung.
# Aufruf: bash deploy/tests/test_update.sh
set -uo pipefail

HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
UPDATE="${HERE}/../update.sh"
BASE="$(mktemp -d)"
FAILURES=0
PASSED=0
SERVER_PID=""

cleanup() {
  [[ -n "$SERVER_PID" ]] && kill "$SERVER_PID" 2>/dev/null
  if [[ -n "$BASE" && -d "$BASE" ]]; then
    rm -rf -- "${BASE:?}"
  fi
}
trap cleanup EXIT

check() {
  local name="$1"
  shift
  if "$@"; then
    PASSED=$((PASSED + 1)); printf '  ok    %s\n' "$name"
  else
    FAILURES=$((FAILURES + 1)); printf '  FEHLER %s\n' "$name"
  fi
}

# Health-Endpunkt-Attrappe (antwortet nur, wenn $BASE/health existiert)
mkdir -p "${BASE}/www/api/v1"
python3 - "$BASE" <<'PY' &
import http.server, os, sys, socketserver
base = sys.argv[1]
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if os.path.exists(os.path.join(base, "health")):
            body = b'{"status": "ok", "database": "ok"}'
            self.send_response(200)
        else:
            body = b'{"status": "degraded"}'
            self.send_response(503)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
with socketserver.TCPServer(("127.0.0.1", 0), H) as server:
    open(os.path.join(base, "port"), "w").write(str(server.server_address[1]))
    server.serve_forever()
PY
SERVER_PID=$!
for _ in $(seq 1 50); do [[ -s "${BASE}/port" ]] && break; sleep 0.1; done
PORT="$(cat "${BASE}/port")"

# Ein Fall: frische Wurzel mit installierter Version 1.0.0 und Release-Verzeichnis 1.1.0
# $1 Name, $2 Verhalten des Installers (ok|fail), $3 API (up|down), $4 gemeldete Version
run_case() {
  local name="$1" installer="$2" api="$3" reported="$4"
  local root="${BASE}/${name}" release="${BASE}/${name}-release"
  mkdir -p "${root}/opt/nexora/releases/1.0.0-a" "${root}/opt/nexora/releases/1.1.0-b" "$release"
  echo "1.0.0" >"${root}/opt/nexora/releases/1.0.0-a/VERSION"
  echo "1.1.0" >"${root}/opt/nexora/releases/1.1.0-b/VERSION"
  ln -s "releases/1.0.0-a" "${root}/opt/nexora/current"
  echo "1.1.0" >"${release}/VERSION"
  rm -f "${BASE}/health"
  [[ "$api" == up ]] && touch "${BASE}/health"

  cat >"${release}/fake-install" <<EOF
#!/bin/sh
echo "install \$*" >>"${root}/calls"
[ "$installer" = ok ] || exit 3
ln -sfn releases/1.1.0-b "${root}/opt/nexora/current"
EOF
  cat >"${release}/fake-backup" <<EOF
#!/bin/sh
echo "backup \$*" >>"${root}/calls"
mkdir -p "${root}/var/backups/nexora/vor-update"
touch "${root}/var/backups/nexora/vor-update/nexora-backup-20261216-120000.tar.gz"
EOF
  cat >"${release}/fake-restore" <<EOF
#!/bin/sh
echo "restore \$*" >>"${root}/calls"
EOF
  cat >"${release}/fake-manage" <<EOF
#!/bin/sh
printf '{\\n  "version": "%s"\\n}\\n' "$reported"
EOF
  chmod +x "${release}"/fake-*
  cp "$UPDATE" "${release}/update.sh"
  (
    export NEXORA_INSTALL_ROOT="$root" NEXORA_SYSTEMCTL=true \
      NEXORA_HEALTH_URL="http://127.0.0.1:${PORT}/api/v1/health" \
      NEXORA_INSTALLER="${release}/fake-install" NEXORA_BACKUP="${release}/fake-backup" \
      NEXORA_RESTORE="${release}/fake-restore" NEXORA_MANAGE="${release}/fake-manage"
    # Bei ausbleibender API nicht 30 s warten
    sed -i 's/seq 1 30/seq 1 2/' "${release}/update.sh"
    bash "${release}/update.sh" >"${root}/out" 2>&1
  )
  echo $? >"${root}/exit"
}

current_of() { readlink "${BASE}/$1/opt/nexora/current"; }
called() { grep -q "^$2" "${BASE}/$1/calls"; }
exit_of() { cat "${BASE}/$1/exit"; }

echo "update.sh"
run_case erfolg ok up 1.1.0
check "Erfolg: Exitcode 0" test "$(exit_of erfolg)" -eq 0
check "Erfolg: neue Version aktiv" test "$(current_of erfolg)" = "releases/1.1.0-b"
check "Erfolg: vorher gesichert" called erfolg "backup --dir"
check "Erfolg: Installer mit --yes" called erfolg "install --yes"
check "Erfolg: keine Wiederherstellung" bash -c "! grep -q '^restore' '${BASE}/erfolg/calls'"

run_case installfehler fail up 1.1.0
check "Installationsfehler: Exitcode 1" test "$(exit_of installfehler)" -eq 1
check "Installationsfehler: alte Version aktiv" test "$(current_of installfehler)" = "releases/1.0.0-a"
check "Installationsfehler: Datenbank zurückgespielt" called installfehler "restore .*nexora-backup-20261216-120000.tar.gz --yes --keep-config"

run_case apiweg ok down 1.1.0
check "API antwortet nicht: Rollback" test "$(current_of apiweg)" = "releases/1.0.0-a"
check "API antwortet nicht: Wiederherstellung" called apiweg "restore"

run_case falscheversion ok up 1.0.0
check "Falsche Version: Rollback" test "$(current_of falscheversion)" = "releases/1.0.0-a"
check "Falsche Version: Meldung" grep -q "nicht 1.1.0" "${BASE}/falscheversion/out"

# Ohne bestehende Installation bricht update.sh vor jeder Änderung ab
mkdir -p "${BASE}/leer-release" "${BASE}/leer"
echo "1.1.0" >"${BASE}/leer-release/VERSION"
cp "$UPDATE" "${BASE}/leer-release/update.sh"
NEXORA_INSTALL_ROOT="${BASE}/leer" bash "${BASE}/leer-release/update.sh" >/dev/null 2>&1
check "Ohne Installation: Abbruch" test $? -ne 0

printf '\n%s bestanden, %s fehlgeschlagen\n' "$PASSED" "$FAILURES"
((FAILURES == 0))
