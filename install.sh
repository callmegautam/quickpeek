#!/usr/bin/env bash
# Installs QuickPeek for the current user: binary in ~/.local/bin, autostart entry, and starts the daemon.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
bin="$HOME/.local/bin/quickpeek"
apps="$HOME/.local/share/applications"
autostart="$HOME/.config/autostart"

stop_daemon() {
    pkill -f "^python3 $bin\$" 2>/dev/null || true
    pkill -f "quickpeek\.py\$" 2>/dev/null || true
}

if [[ "${1:-}" == "--uninstall" ]]; then
    stop_daemon
    rm -f "$bin" "$autostart/quickpeek.desktop" "$apps/quickpeek.desktop"
    echo "QuickPeek removed. Its shortcut entry can be cleared in System Settings > Shortcuts."
    exit 0
fi

missing=()
python3 -c "import PySide6.QtMultimediaWidgets, PySide6.QtPdfWidgets" 2>/dev/null || missing+=("PySide6 (with QtMultimedia and QtPdf)")
python3 -c "import gi; gi.require_version('Atspi', '2.0'); from gi.repository import Atspi" 2>/dev/null || missing+=("PyGObject with the Atspi typelib")
if ((${#missing[@]})); then
    echo "Missing dependencies:" >&2
    printf '  - %s\n' "${missing[@]}" >&2
    echo "On Fedora: sudo dnf install python3-pyside6 python3-gobject at-spi2-core" >&2
    exit 1
fi

install -Dm755 "$here/quickpeek.py" "$bin"
mkdir -p "$apps" "$autostart"

desktop_entry() {
    cat <<DESKTOP
[Desktop Entry]
Type=Application
Name=QuickPeek
Comment=Quick preview for the file selected in Dolphin
Exec=$bin
Icon=document-preview
Terminal=false
NoDisplay=true
DESKTOP
}
desktop_entry > "$apps/quickpeek.desktop"
{ desktop_entry; echo "X-KDE-autostart-phase=2"; } > "$autostart/quickpeek.desktop"

stop_daemon
sleep 0.3
setsid -f "$bin" >/dev/null 2>&1
echo "QuickPeek installed and running. Select a file in Dolphin and press Ctrl+Space."
