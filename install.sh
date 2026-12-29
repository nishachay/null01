#!/usr/bin/env bash
set -euo pipefail

# Null 01 — Native Desktop App Installer (zero-sudo)
REPO_DIR="$(cd "$(dirname "$0")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR"
chmod +x "$REPO_DIR/desktop_app.py"
cp "$REPO_DIR/packaging/null01.svg" "$ICON_DIR/null01.svg"

cat > "$BIN_DIR/null01" <<INNER
#!/usr/bin/env bash
set -euo pipefail
REPO_DIR="$REPO_DIR"
exec /usr/bin/python3 "\$REPO_DIR/desktop_app.py" "\$@"
INNER
chmod +x "$BIN_DIR/null01"

cat > "$APP_DIR/null01.desktop" <<INNER
[Desktop Entry]
Type=Application
Name=Null 01
Comment=Smart ring for cursor, clicks, scroll, and dictation on Linux
Exec=$BIN_DIR/null01
Icon=null01
Terminal=false
Categories=Utility;HardwareSettings;
StartupWMClass=null01
INNER

AUTO_DIR="$HOME/.config/autostart"
mkdir -p "$AUTO_DIR"
cat > "$AUTO_DIR/null01.desktop" <<INNER
[Desktop Entry]
Type=Application
Name=Null 01
Comment=Smart ring for cursor, clicks, scroll, and dictation on Linux
Exec=$BIN_DIR/null01 --tray
Icon=null01
StartupWMClass=null01
Terminal=false
X-GNOME-Autostart-enabled=true
INNER

command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APP_DIR" 2>/dev/null || true
command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f "$HOME/.local/share/icons/hicolor" 2>/dev/null || true

echo "Installed Null 01:"
echo "  Launcher:  $BIN_DIR/null01"
echo "  Desktop:   $APP_DIR/null01.desktop"
echo "  Autostart: $AUTO_DIR/null01.desktop"
echo "  Icon:      $ICON_DIR/null01.svg"
