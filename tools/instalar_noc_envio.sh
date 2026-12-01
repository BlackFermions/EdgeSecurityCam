#!/usr/bin/env bash
# Servicio independiente de entrega SIA RP/TEST; no modifica CamDetector ni EmisorNodo.
set -euo pipefail
RAIZ="$(cd "$(dirname "$0")/.." && pwd)"
PY="$RAIZ/.venv/bin/python"
USUARIO="$(id -un)"

if [[ "$EUID" -eq 0 ]]; then
    echo "Ejecuta con tu usuario habitual, sin sudo delante de bash." >&2
    exit 1
fi
[[ -x "$PY" ]] || { echo "No se encontró el entorno: $PY" >&2; exit 1; }
if [[ ! -e "$RAIZ/config/noc_envio.toml" ]]; then
    cp "$RAIZ/config/noc_envio.example.toml" "$RAIZ/config/noc_envio.toml"
fi
"$PY" "$RAIZ/tools/noc_enviar.py" --comprobar
sudo -v
sudo tee /etc/systemd/system/camdetector-noc.service >/dev/null <<EOF
[Unit]
Description=Alarmas y resultados faciales CamDetector a NOC SIA RP TEST
Wants=network-online.target
After=network-online.target camdetector.service time-sync.target

[Service]
Type=simple
User=$USUARIO
WorkingDirectory=$RAIZ
ExecStart="$PY" -u "$RAIZ/tools/noc_enviar.py"
Restart=on-failure
RestartSec=10
TimeoutStopSec=20
Nice=10
UMask=0077

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable camdetector-noc.service
sudo systemctl restart camdetector-noc.service
echo "Envío automático RP/TEST instalado. Configuración: $RAIZ/config/noc_envio.toml"
systemctl status camdetector-noc.service --no-pager
