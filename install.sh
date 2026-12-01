#!/usr/bin/env bash
# Install Folio: a systemd user service on 127.0.0.1:7316 and a "Folio" entry
# in the Omarchy app launcher that opens it as a web app.
#
#   ./install.sh            install or refresh
#   ./install.sh launcher   only the launcher entry (when the Omarchy plugin runs Folio)
#   ./install.sh uninstall  remove the service and the launcher entry
#
# The service belongs to systemd, never to a terminal pane, so it survives the
# pane that started it (house rule: shared services belong to systemd).
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PORT=${FOLIO_PORT:-7316}
UNIT=$HOME/.config/systemd/user/folio.service
URL="http://127.0.0.1:$PORT/"

if [[ ${1:-} == uninstall ]]; then
  systemctl --user disable --now folio.service 2>/dev/null || true
  rm -f "$UNIT"
  systemctl --user daemon-reload
  if command -v omarchy-webapp-remove >/dev/null; then omarchy-webapp-remove Folio 2>/dev/null || true; fi
  rm -f "$HOME/.local/share/applications/Folio.desktop"
  echo "Folio removed. Cards you added to the launcher stay; remove them with omarchy-webapp-remove <name>."
  exit 0
fi

add_launcher() {
  [[ -f $HERE/static/folio-icon.png ]] || rsvg-convert -w 256 -h 256 "$HERE/static/folio-icon.svg" -o "$HERE/static/folio-icon.png"
  omarchy-webapp-install Folio "$URL" "$HERE/static/folio-icon.png" >/dev/null
}

if [[ ${1:-} == launcher ]]; then
  add_launcher
  echo "Folio is in the app launcher. It opens $URL."
  exit 0
fi

mkdir -p "$(dirname "$UNIT")"
cat >"$UNIT" <<EOF
[Unit]
Description=Folio — an app store for our own projects ($URL)
After=graphical-session.target
PartOf=graphical-session.target

[Service]
ExecStart=/usr/bin/python3 $HERE/folio.py serve --port $PORT
Restart=on-failure
RestartSec=2

[Install]
WantedBy=graphical-session.target
EOF
systemctl --user daemon-reload
systemctl --user enable folio.service >/dev/null
systemctl --user restart folio.service

for _ in $(seq 1 30); do
  curl -fs -o /dev/null "$URL" && break
  sleep 0.2
done
curl -fs -o /dev/null "$URL" || { echo "Folio did not answer on $URL" >&2; systemctl --user status folio.service --no-pager >&2; exit 1; }

add_launcher
echo "Folio is running on $URL and is in the app launcher as Folio."
