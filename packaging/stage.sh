#!/usr/bin/env bash
set -euo pipefail
install -D -m 0644 meshzero.py "$STAGE$APP_INSTALL_DIR/meshzero.py"
install -D -m 0644 system/cardputerzero.yaml "$STAGE/etc/meshtasticd/config.d/cardputerzero.yaml"
install -D -m 0644 system/cap-lora.conf "$STAGE/etc/systemd/system/meshtasticd.service.d/cap-lora.conf"
install -D -m 0644 system/99-meshzero-backlight.rules "$STAGE/etc/udev/rules.d/99-meshzero-backlight.rules"
tmp=$(mktemp)
cat >"$tmp" <<'SH'
#!/bin/sh
# Lanzador de MeshZero
APPDIR=/usr/share/APPLaunch/apps/meshzero
PY="$APPDIR/venv/bin/python3"
[ -x "$PY" ] || PY=python3
if [ "$(id -u)" = 0 ] || [ -w /dev/fb0 ]; then
    exec "$PY" "$APPDIR/meshzero.py" "$@"
fi
exec sudo -n -E "$PY" "$APPDIR/meshzero.py" "$@"
SH
install -D -m 0755 "$tmp" "$STAGE$INSTALL_PREFIX/bin/meshzero"
rm -f "$tmp"
# conffiles: no pisar cambios del usuario en /etc al actualizar
printf '%s\n' /etc/meshtasticd/config.d/cardputerzero.yaml \
    /etc/systemd/system/meshtasticd.service.d/cap-lora.conf \
    /etc/udev/rules.d/99-meshzero-backlight.rules > "$STAGE/DEBIAN/conffiles"
