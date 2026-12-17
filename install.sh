#!/usr/bin/env bash
# Installs ki-modus for the current user: the command, the app menu entry, a desktop icon, Meta+Ctrl+K and a
# config to edit. Safe to run again (the config is never overwritten). Needs Python 3.11+ and PySide6.
set -euo pipefail
cd "$(dirname "$0")"

BIN="$HOME/.local/bin/ki-modus"
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}/ki-modus/config.toml"
KEY="${KI_MODUS_KEY:-Meta+Ctrl+K}"

python3 -c 'import PySide6' 2>/dev/null || { echo "!! PySide6 is missing (Arch: pacman -S pyside6)"; exit 1; }

install -Dm755 ki_modus.py "$BIN"
sed "s|@BIN@|$BIN|" ki-modus.desktop | install -Dm644 /dev/stdin "$APPS/ki-modus.desktop"

desk=$(xdg-user-dir DESKTOP 2>/dev/null || echo "$HOME/Desktop")
if [ -d "$desk" ]; then
  sed "s|@BIN@|$BIN|" ki-modus.desktop | install -Dm755 /dev/stdin "$desk/ki-modus.desktop"
fi

[ -f "$CONF" ] || install -Dm644 config.example.toml "$CONF"

ICONS="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor"
for s in 512 256 128 64 48; do
  install -Dm644 "icons/ki-modus-$s.png" "$ICONS/${s}x${s}/apps/ki-modus.png"
done
gtk-update-icon-cache -q -f -t "$ICONS" 2>/dev/null || true

# KDE global shortcut for the app's launch action; KWin reads it at the next login
if command -v kwriteconfig6 >/dev/null; then
  kwriteconfig6 --file kglobalshortcutsrc --group services --group ki-modus.desktop --key _launch "$KEY"
fi

echo "ki-modus installed: $BIN"
echo "  config:   $CONF"
echo "  toggle:   desktop icon, app menu \"KI-Modus\", $KEY (after the next login) or 'ki-modus' in a terminal"
