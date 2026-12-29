#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

DEVICE_MAC="${NULL01_MAC:-${SILENTBAND_MAC:-}}"

if [ ! -w /dev/uinput ]; then
  echo "Error: /dev/uinput is not writable by $(id -un)." >&2
  echo "Install the udev rule once instead of chmod 0666:" >&2
  echo "  sudo cp \"$PWD/packaging/99-null01-uinput.rules\" /etc/udev/rules.d/" >&2
  echo "  sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=misc --sysname-match=uinput" >&2
  echo "  sudo usermod -aG input \"$(id -un)\"  # then log out and back in" >&2
  exit 1
fi

# Auto-recover from a stale BlueZ connection left by a crashed session
if [ -n "$DEVICE_MAC" ] && command -v bluetoothctl >/dev/null 2>&1; then
  if bluetoothctl info "$DEVICE_MAC" 2>/dev/null | grep -q "Connected: yes"; then
    echo "Stale BlueZ session detected for $DEVICE_MAC — disconnecting..."
    bluetoothctl disconnect "$DEVICE_MAC" >/dev/null 2>&1 || true
    sleep 1
  fi
fi

python3 -c "import bleak, evdev" 2>/dev/null || {
  echo "Missing Python dependencies (bleak, evdev). Install with:" >&2
  echo "  pip3 install --user -r requirements.txt" >&2
  exit 1
}

exec python3 studio_server.py "$@"
