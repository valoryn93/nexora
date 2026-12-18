#!/usr/bin/env bash
# Baut das Release-Archiv dist/nexora-<version>.tar.gz.
#
# Benötigt: uv, Node.js >= 22, npm, Internetzugang zu PyPI und npm.
# Das Archiv enthält alle Python-Wheels (manylinux, CPython 3.13, x86_64), damit
# die Installation auf dem Zielsystem ohne Zugriff auf PyPI auskommt.

set -Eeuo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
readonly ROOT
readonly BUILD_DIR="${ROOT}/build"
readonly DIST_DIR="${ROOT}/dist"

die() { printf 'Fehler: %s\n' "$*" >&2; exit 1; }
log() { printf '==> %s\n' "$*"; }

VERSION="$(sed -n 's/^version = "\(.*\)"$/\1/p' "${ROOT}/backend/pyproject.toml" | head -n1)"
readonly VERSION
[[ -n "$VERSION" ]] || die "Version in backend/pyproject.toml nicht gefunden."
FRONTEND_VERSION="$(node -p "require('${ROOT}/frontend/package.json').version")"
[[ "$FRONTEND_VERSION" == "$VERSION" ]] \
  || die "Versionen weichen ab: Backend ${VERSION}, Frontend ${FRONTEND_VERSION}."
grep -q "^Version ${VERSION} " "${ROOT}/CHANGELOG.md" \
  || die "CHANGELOG.md enthält keinen Eintrag für Version ${VERSION}."

readonly STAGE="${BUILD_DIR}/nexora-${VERSION}"
rm -rf "$STAGE"
mkdir -p "${STAGE}/wheels" "$DIST_DIR"

log "Frontend bauen"
(cd "${ROOT}/frontend" && npm ci --no-audit --no-fund && npm run build)
cp -a "${ROOT}/frontend/dist" "${STAGE}/frontend"

log "Backend-Wheel bauen"
(cd "${ROOT}/backend" && rm -rf dist && uv build --wheel --quiet)
cp "${ROOT}/backend/dist/nexora-${VERSION}-py3-none-any.whl" "${STAGE}/wheels/"

log "Abhängigkeiten mit Hashes exportieren"
(cd "${ROOT}/backend" && uv export --frozen --no-dev --no-emit-project --no-header \
  --format requirements-txt) >"${STAGE}/requirements.txt"

log "Wheels für das Zielsystem herunterladen"
(cd "${ROOT}/backend" && uv run --quiet --with pip python -m pip download \
  --quiet --disable-pip-version-check --require-hashes --only-binary=:all: \
  --implementation cp --python-version 3.13 --abi cp313 --abi abi3 --abi none \
  --platform manylinux_2_28_x86_64 --platform manylinux_2_17_x86_64 \
  --platform manylinux2014_x86_64 --platform any \
  -r "${STAGE}/requirements.txt" -d "${STAGE}/wheels")

log "Probeinstallation: nur Paket-Wheels, ohne Internet, jedes Modul importieren"
# Fängt fehlende Laufzeitabhängigkeiten ab (z. B. ein Paket, das nur in der
# Entwicklungsumgebung installiert ist) – genau so installiert install.sh.
PROBE="$(mktemp -d)"
uv venv --quiet --python 3.13 "${PROBE}/venv"
uv pip install --quiet --python "${PROBE}/venv/bin/python" --offline --no-index \
  --find-links "${STAGE}/wheels" --require-hashes -r "${STAGE}/requirements.txt" \
  || die "Abhängigkeiten lassen sich nicht offline installieren."
uv pip install --quiet --python "${PROBE}/venv/bin/python" --offline --no-index --no-deps \
  "${STAGE}/wheels/nexora-${VERSION}-py3-none-any.whl"
(cd "$PROBE" && "${PROBE}/venv/bin/python" -I - <<'PY') || die "Probeimport fehlgeschlagen – fehlt eine Abhängigkeit in pyproject.toml?"
import importlib, pkgutil, nexora
names = [m.name for m in pkgutil.walk_packages(nexora.__path__, "nexora.")
         if ".migrations.versions." not in m.name]
for name in names:
    importlib.import_module(name)
print(f"{len(names)} Module importiert")
PY
"${PROBE}/venv/bin/nexora-manage" version >/dev/null || die "nexora-manage startet nicht."
rm -rf "$PROBE"

log "Dateien zusammenstellen"
install -m 0755 "${ROOT}/deploy/install.sh" "${STAGE}/install.sh"
mkdir -p "${STAGE}/deploy"
cp -a "${ROOT}/deploy/systemd" "${ROOT}/deploy/caddy" "${ROOT}/deploy/config" "${STAGE}/deploy/"
install -m 0755 "${ROOT}/deploy/backup.sh" "${ROOT}/deploy/restore.sh" "${STAGE}/deploy/"
install -m 0755 "${ROOT}/deploy/update.sh" "${STAGE}/update.sh"
if [[ -f "${ROOT}/docs/Nexora-Dokumentation.pdf" ]]; then
  mkdir -p "${STAGE}/docs"
  cp "${ROOT}/docs/Nexora-Dokumentation.pdf" "${STAGE}/docs/"
fi
cp "${ROOT}/README.md" "${ROOT}/CHANGELOG.md" "${STAGE}/"
printf '%s\n' "$VERSION" >"${STAGE}/VERSION"

SUMS_TMP="$(mktemp)"
(cd "$STAGE" && find . -type f -printf '%P\n' | LC_ALL=C sort | xargs -d '\n' sha256sum) >"$SUMS_TMP"
mv "$SUMS_TMP" "${STAGE}/SHA256SUMS"
chmod 0644 "${STAGE}/SHA256SUMS"

readonly ARCHIVE="${DIST_DIR}/nexora-${VERSION}.tar.gz"
tar --owner=0 --group=0 --sort=name -C "$BUILD_DIR" -czf "$ARCHIVE" "nexora-${VERSION}"
(cd "$DIST_DIR" && sha256sum "nexora-${VERSION}.tar.gz" >"nexora-${VERSION}.tar.gz.sha256")
log "Fertig: ${ARCHIVE}"
