#!/usr/bin/env bash
set -euo pipefail

# Build Debian/Ubuntu installer: dist/null01_0.1.0_amd64.deb
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VERSION="${1:-0.1.0}"
PKG_NAME="null01_${VERSION}_amd64"
STAGE="$ROOT/build/$PKG_NAME"
DIST="$ROOT/dist"

rm -rf "$STAGE"
mkdir -p \
  "$STAGE/DEBIAN" \
  "$STAGE/usr/share/null01" \
  "$STAGE/usr/bin" \
  "$STAGE/usr/share/applications" \
  "$STAGE/etc/xdg/autostart" \
  "$STAGE/usr/share/icons/hicolor/scalable/apps" \
  "$STAGE/usr/lib/udev/rules.d" \
  "$DIST"

cp "$ROOT/desktop_app.py" "$ROOT/hud_overlay.py" "$ROOT/studio_server.py" \
   "$ROOT/run.sh" "$ROOT/requirements.txt" \
   "$ROOT/LICENSE" "$ROOT/THIRD_PARTY_NOTICES.md" \
   "$STAGE/usr/share/null01/"
cp -r "$ROOT/app" "$ROOT/daemon" "$STAGE/usr/share/null01/"
mkdir -p "$STAGE/usr/share/null01/packaging" "$STAGE/usr/share/null01/models"
cp "$ROOT/packaging/null01.svg" "$STAGE/usr/share/null01/packaging/"
find "$STAGE/usr/share/null01" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

for m in intent_net.onnx pointer_net.onnx; do
  [ -f "$ROOT/models/$m" ] && cp "$ROOT/models/$m" "$STAGE/usr/share/null01/models/"
done

chmod 0755 "$STAGE/usr/share/null01/desktop_app.py" \
           "$STAGE/usr/share/null01/hud_overlay.py" \
           "$STAGE/usr/share/null01/run.sh"

cp "$ROOT/packaging/null01.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/null01.svg"

cat > "$STAGE/usr/bin/null01" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
exec /usr/bin/python3 /usr/share/null01/desktop_app.py "$@"
EOF
chmod 0755 "$STAGE/usr/bin/null01"

cat > "$STAGE/usr/share/applications/null01.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Null 01
Comment=Smart ring for cursor, clicks, scroll, and dictation on Linux
Exec=/usr/bin/null01
Icon=null01
Terminal=false
Categories=Utility;Settings;HardwareSettings;
StartupWMClass=null01
EOF

cat > "$STAGE/etc/xdg/autostart/null01.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Null 01
Comment=Smart ring for cursor, clicks, scroll, and dictation on Linux
Exec=/usr/bin/null01 --tray
Icon=null01
StartupWMClass=null01
Terminal=false
X-GNOME-Autostart-enabled=true
EOF

cp "$ROOT/packaging/99-null01-uinput.rules" "$STAGE/usr/lib/udev/rules.d/99-null01-uinput.rules"

cat > "$STAGE/DEBIAN/control" <<EOF
Package: null01
Version: $VERSION
Section: utils
Priority: optional
Architecture: amd64
Maintainer: nishachay <nishachay@users.noreply.github.com>
Homepage: https://github.com/nishachay/null01
Depends: python3, python3-gi, python3-cairo, python3-requests, python3-bleak, python3-evdev, python3-numpy, gir1.2-gtk-3.0, gir1.2-webkit2-4.1, gir1.2-appindicator3-0.1, libnotify-bin
Recommends: python3-onnxruntime, wl-clipboard, pipewire-bin
Description: Null 01 — smart ring companion for Linux
 Native GTK 3 + WebKit2 companion app, floating click-through Mini HUD,
 system tray controller, and BLE motion/tap daemon for Null 01 smart rings.
 Optional Python filters (vqf, imufusion) can be installed via pip.
EOF

cat > "$STAGE/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
command -v udevadm >/dev/null 2>&1 && udevadm control --reload-rules && udevadm trigger --subsystem-match=misc --sysname-match=uinput || true
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database /usr/share/applications || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f /usr/share/icons/hicolor || true
exit 0
EOF
chmod 0755 "$STAGE/DEBIAN/postinst"

dpkg-deb --build --root-owner-group "$STAGE" "$DIST/${PKG_NAME}.deb"
rm -rf "$STAGE"
ls -lh "$DIST/${PKG_NAME}.deb"
