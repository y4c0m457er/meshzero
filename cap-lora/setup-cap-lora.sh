#!/bin/sh
# ZeroMesh: configura meshtasticd para el Cap LoRa-1262 en la CardputerZero.
# Se ejecuta a mano, una vez:  sudo /usr/share/APPLaunch/apps/zeromesh/cap-lora/setup-cap-lora.sh
# Copia la configuracion del Cap a /etc (pines, alimentacion y GPS) y reinicia meshtasticd.
set -e
HERE=$(dirname "$0")
if [ "$(id -u)" != 0 ]; then
    echo "Ejecutalo con sudo." >&2
    exit 1
fi
install -D -m 0644 "$HERE/cardputerzero.yaml" /etc/meshtasticd/config.d/cardputerzero.yaml
install -D -m 0644 "$HERE/cap-lora.conf" /etc/systemd/system/meshtasticd.service.d/cap-lora.conf
systemctl daemon-reload
systemctl restart meshtasticd || true
echo "Listo: meshtasticd configurado para el Cap LoRa-1262."
