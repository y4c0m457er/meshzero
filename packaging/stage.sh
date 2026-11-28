#!/usr/bin/env bash
set -euo pipefail
install -D -m 0644 zeromesh.py "$STAGE$APP_INSTALL_DIR/zeromesh.py"
# Configuracion del Cap LoRa: se instala junto a la app y el usuario la aplica
# con cap-lora/setup-cap-lora.sh (no se toca /etc automaticamente).
install -D -m 0644 cap-lora/cardputerzero.yaml "$STAGE$APP_INSTALL_DIR/cap-lora/cardputerzero.yaml"
install -D -m 0644 cap-lora/cap-lora.conf "$STAGE$APP_INSTALL_DIR/cap-lora/cap-lora.conf"
install -D -m 0755 cap-lora/setup-cap-lora.sh "$STAGE$APP_INSTALL_DIR/cap-lora/setup-cap-lora.sh"
tmp=$(mktemp)
cat >"$tmp" <<'SH'
#!/bin/sh
# Lanzador de ZeroMesh
APPDIR=/usr/share/APPLaunch/apps/zeromesh
PY="$APPDIR/venv/bin/python3"
[ -x "$PY" ] || PY=python3
exec "$PY" "$APPDIR/zeromesh.py" "$@"
SH
install -D -m 0755 "$tmp" "$STAGE$INSTALL_PREFIX/bin/zeromesh"
rm -f "$tmp"
