#!/usr/bin/env python3
"""QuickPeek: Quick Look style previews for the file selected in Dolphin on KDE Plasma."""

import argparse
import html
import os
import sys
import tarfile
import zipfile
from datetime import datetime

# Keep Qt's FFmpeg backend off CUDA: an idle CUDA context keeps nvidia_uvm busy and its suspend path crashes the kernel on lid close.
os.environ.setdefault("QT_FFMPEG_DECODING_HW_DEVICE_TYPES", "vaapi")
os.environ.setdefault("QT_FFMPEG_ENCODING_HW_DEVICE_TYPES", "vaapi")

import gi

gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio, GLib  # noqa: E402
from PySide6.QtCore import QFileInfo, QKeyCombination, QMimeDatabase, QSize, Qt, QTimer, QUrl  # noqa: E402
from PySide6.QtGui import QFontDatabase, QIcon, QImageReader, QKeySequence, QMovie, QPixmap, QShortcut  # noqa: E402
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer  # noqa: E402
from PySide6.QtMultimediaWidgets import QVideoWidget  # noqa: E402
from PySide6.QtPdf import QPdfDocument  # noqa: E402
from PySide6.QtPdfWidgets import QPdfView  # noqa: E402
from PySide6.QtWidgets import (  # noqa: E402
    QApplication,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSlider,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

__version__ = "0.1.0"

APP_ID = "quickpeek"
BUS_NAME = "dev.quickpeek.Daemon"
OBJ_PATH = "/dev/quickpeek/Daemon"
IFACE_XML = """
<node>
  <interface name="dev.quickpeek.Daemon">
    <method name="Toggle"/>
    <method name="Show"><arg type="as" name="paths" direction="in"/></method>
  </interface>
</node>
"""

SHORTCUT_ID = [APP_ID, "toggle", "QuickPeek", "Quick preview selected file"]
DEFAULT_SHORTCUT = QKeyCombination(Qt.ControlModifier, Qt.Key_Space).toCombined()

# kglobalaccel setShortcutKeys flags
KGA_IS_DEFAULT = 1
KGA_SET_PRESENT = 2
KGA_NO_AUTOLOADING = 4

# The window may not be mapped yet on the first show, so also catch it when it appears.
ACTIVATE_JS = f"""
function isOurs(w) {{
    return w.resourceClass === "{APP_ID}" || w.desktopFileName === "{APP_ID}";
}}
const existing = workspace.windowList().find(isOurs);
if (existing) {{
    workspace.activeWindow = existing;
}} else {{
    workspace.windowAdded.connect(w => {{ if (isOurs(w)) workspace.activeWindow = w; }});
}}
"""

TEXT_LIMIT = 512 * 1024
LIST_LIMIT = 2000
MAX_NAV_ITEMS = 5000
EXTRA_TEXT_MIMES = {
    "application/json",
    "application/xml",
    "application/x-yaml",
    "application/toml",
    "application/javascript",
    "application/x-shellscript",
    "application/sql",
}

MIME_DB = QMimeDatabase()


def human_size(n):
    for unit in ("B", "KiB", "MiB", "GiB"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TiB"


def fmt_time(ms):
    s = max(0, ms // 1000)
    if s >= 3600:
        return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}"
    return f"{s // 60}:{s % 60:02d}"


def fit_within(size, bound):
    """Scales size down to fit inside bound, never up."""
    if size.width() > bound.width() or size.height() > bound.height():
        return size.scaled(bound, Qt.KeepAspectRatio)
    return QSize(size)


def screen_size(widget):
    return (widget.screen() or QApplication.primaryScreen()).availableGeometry().size()


def dbus_call(bus, dest, path, iface, method, sig=None, args=None, timeout=-1):
    params = GLib.Variant(sig, args) if sig else None
    return bus.call_sync(dest, path, iface, method, params, None, Gio.DBusCallFlags.NONE, timeout, None)


class DolphinReader:
    """Reads the selected files of the focused Dolphin window over AT-SPI."""

    PRUNED_ROLES = {
        Atspi.Role.MENU_BAR,
        Atspi.Role.MENU,
        Atspi.Role.POPUP_MENU,
        Atspi.Role.LIST_ITEM,
        Atspi.Role.TOOL_BAR,
        Atspi.Role.STATUS_BAR,
        Atspi.Role.SLIDER,
    }
    PRUNED_PANELS = {"Information", "Folders", "Terminal", "Places"}

    @staticmethod
    def _children(acc):
        for i in range(acc.get_child_count()):
            child = acc.get_child_at_index(i)
            if child is not None:
                yield child

    def _find_views(self, acc, depth=0):
        role = acc.get_role()
        # Dolphin describes each file view as "... in location file:///path".
        if role == Atspi.Role.LIST and " location " in f" {acc.get_description() or ''}":
            yield acc
            return
        if role in self.PRUNED_ROLES or depth > 16:
            return
        if role == Atspi.Role.PANEL and acc.get_name() in self.PRUNED_PANELS:
            return
        for child in self._children(acc):
            yield from self._find_views(child, depth + 1)

    def _active_frame(self):
        for app in self._children(Atspi.get_desktop(0)):
            if (app.get_name() or "") != "dolphin":
                continue
            for frame in self._children(app):
                if frame.get_state_set().contains(Atspi.StateType.ACTIVE):
                    return frame
        return None

    @staticmethod
    def _location(view):
        desc = view.get_description() or ""
        url = QUrl(desc.rsplit(" location ", 1)[-1].strip())
        return url.toLocalFile() if url.isLocalFile() else None

    @staticmethod
    def _selected_names(view):
        names = []
        for k in range(Atspi.Selection.get_n_selected_children(view)):
            child = Atspi.Selection.get_selected_child(view, k)
            if child is not None:
                names.append(child.get_name())
        return names

    def selection(self):
        """Returns (selected_paths, view_handle), or None when Dolphin is not focused or nothing is selected."""
        try:
            frame = self._active_frame()
            if frame is None:
                return None
            candidates = []
            for view in self._find_views(frame):
                directory = self._location(view)
                if not directory:
                    continue
                # Views in background tabs report a selection but yield no items, so they drop out here.
                names = self._selected_names(view)
                if not names:
                    continue
                focused = view.get_state_set().contains(Atspi.StateType.FOCUSED)
                candidates.append((focused, view, directory, names))
            if not candidates:
                return None
            _, view, directory, names = max(candidates, key=lambda c: c[0])
            return [os.path.join(directory, n) for n in names], (view, directory)
        except GLib.Error:
            return None

    @staticmethod
    def items_in_view_order(handle):
        view, directory = handle
        try:
            out = []
            for i in range(min(view.get_child_count(), MAX_NAV_ITEMS)):
                child = view.get_child_at_index(i)
                if child is not None and child.get_role() == Atspi.Role.LIST_ITEM:
                    out.append(os.path.join(directory, child.get_name()))
            return out
        except GLib.Error:
            return []


class MediaView(QWidget):
    def __init__(self, on_video_size=None):
        super().__init__()
        self.on_video_size = on_video_size
        self.player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        self.player.setAudioOutput(self.audio)
        self.player.setLoops(QMediaPlayer.Loops.Infinite)
        self.video = QVideoWidget()
        self.player.setVideoOutput(self.video)
        self.cover = QLabel(alignment=Qt.AlignCenter)
        self.slider = QSlider(Qt.Horizontal)
        self.time = QLabel("0:00 / 0:00")
        self.error = QLabel(alignment=Qt.AlignCenter)
        self.error.setWordWrap(True)
        self.error.hide()

        bar = QHBoxLayout()
        bar.setContentsMargins(10, 4, 10, 6)
        bar.addWidget(self.slider, 1)
        bar.addWidget(self.time)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.video, 1)
        layout.addWidget(self.cover, 1)
        layout.addWidget(self.error)
        layout.addLayout(bar)

        self.player.durationChanged.connect(lambda d: self.slider.setRange(0, d))
        self.player.positionChanged.connect(self._on_position)
        self.player.errorOccurred.connect(self._on_error)
        self.video.videoSink().videoSizeChanged.connect(self._on_video_size)
        self.slider.sliderMoved.connect(self.player.setPosition)

    def _on_position(self, pos):
        if not self.slider.isSliderDown():
            self.slider.setValue(pos)
        self.time.setText(f"{fmt_time(pos)} / {fmt_time(self.player.duration())}")

    def _on_video_size(self):
        size = self.video.videoSink().videoSize()
        if self.on_video_size and size.isValid() and not size.isEmpty():
            self.on_video_size(size)

    def _on_error(self, _error, message):
        self.error.setText(f"Cannot play this file: {message}")
        self.error.show()

    def load(self, path, is_video, icon):
        self.error.hide()
        self.video.setVisible(is_video)
        self.cover.setVisible(not is_video)
        if not is_video:
            self.cover.setPixmap(icon.pixmap(160, 160))
        self.player.setSource(QUrl.fromLocalFile(path))
        self.player.play()

    def toggle_play(self):
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def seek(self, delta_ms):
        self.player.setPosition(max(0, self.player.position() + delta_ms))

    def toggle_mute(self):
        self.audio.setMuted(not self.audio.isMuted())

    def stop(self):
        self.player.stop()
        self.player.setSource(QUrl())

    def mousePressEvent(self, _event):
        self.toggle_play()


class ImageView(QLabel):
    def __init__(self):
        super().__init__(alignment=Qt.AlignCenter)
        self.setMinimumSize(1, 1)
        self._pixmap = None
        self._movie = None

    def load(self, path):
        """Shows the image and returns its size, or None if it cannot be decoded."""
        self.clear_media()
        reader = QImageReader(path)
        reader.setAutoTransform(True)
        if reader.supportsAnimation() and reader.imageCount() > 1:
            self._movie = QMovie(path)
            self._movie.frameChanged.connect(self._on_frame)
            self._movie.start()
            return reader.size()
        image = reader.read()
        if image.isNull():
            return None
        self._pixmap = QPixmap.fromImage(image)
        self._rescale()
        return image.size()

    def _on_frame(self):
        self._pixmap = self._movie.currentPixmap()
        self._rescale()

    def clear_media(self):
        if self._movie:
            self._movie.stop()
            self._movie.deleteLater()
            self._movie = None
        self._pixmap = None
        self.clear()

    def _rescale(self):
        if self._pixmap is None or self._pixmap.isNull():
            return
        pix = self._pixmap
        if pix.width() > self.width() or pix.height() > self.height():
            pix = pix.scaled(self.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.setPixmap(pix)

    def resizeEvent(self, event):
        self._rescale()
        super().resizeEvent(event)


class InfoView(QWidget):
    def __init__(self):
        super().__init__()
        self.icon = QLabel(alignment=Qt.AlignCenter)
        self.text = QLabel(alignment=Qt.AlignCenter)
        self.text.setWordWrap(True)
        self.text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout = QVBoxLayout(self)
        layout.addStretch(1)
        layout.addWidget(self.icon)
        layout.addSpacing(12)
        layout.addWidget(self.text)
        layout.addStretch(1)

    def load(self, icon, rich_text):
        self.icon.setPixmap(icon.pixmap(128, 128))
        self.text.setText(rich_text)


class KWinActivator:
    """Focuses our window through a KWin script.

    On Wayland, focus stealing prevention ignores activateWindow() from a window shown in response to a
    global shortcut, so without this the preview would open behind or unfocused and swallow no keys.
    """

    def __init__(self, bus):
        self.bus = bus
        self.counter = 0
        self.script = os.path.join(GLib.get_user_runtime_dir(), f"{APP_ID}-activate.js")

    def _call(self, path, iface, method, sig=None, args=None, done=None):
        params = GLib.Variant(sig, args) if sig else None
        self.bus.call("org.kde.KWin", path, iface, method, params, None, Gio.DBusCallFlags.NONE, 2000, None, done)

    def activate(self):
        with open(self.script, "w") as f:
            f.write(ACTIVATE_JS)
        # A fresh name per call avoids racing the unload of the previous run.
        self.counter += 1
        name = f"{APP_ID}-activate-{self.counter}"

        def unload():
            self._call("/Scripting", "org.kde.kwin.Scripting", "unloadScript", "(s)", (name,))
            return False

        def loaded(conn, result):
            try:
                script_id = conn.call_finish(result).unpack()[0]
            except GLib.Error:
                return
            self._call(
                f"/Scripting/Script{script_id}",
                "org.kde.kwin.Script",
                "run",
                done=lambda *_: GLib.timeout_add(1000, unload),
            )

        self._call("/Scripting", "org.kde.kwin.Scripting", "loadScript", "(ss)", (self.script, name), done=loaded)


class Previewer(QWidget):
    def __init__(self, activator=None):
        super().__init__()
        self.activator = activator
        self.setWindowTitle("QuickPeek")
        self.setWindowIcon(QIcon.fromTheme("document-preview"))
        self.paths = []
        self.index = 0
        self.nav_handle = None
        self.nav_items = None

        self.stack = QStackedWidget()
        self.image = ImageView()
        self.media = MediaView(on_video_size=self._fit_video)
        self.pdf_doc = QPdfDocument(self)
        self.pdf = QPdfView()
        self.pdf.setDocument(self.pdf_doc)
        self.pdf.setPageMode(QPdfView.PageMode.MultiPage)
        self.pdf.setZoomMode(QPdfView.ZoomMode.FitToWidth)
        self.text = QPlainTextEdit(readOnly=True)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.markdown = QTextBrowser()
        self.markdown.setOpenExternalLinks(True)
        self.info = InfoView()
        for widget in (self.image, self.media, self.pdf, self.text, self.markdown, self.info):
            self.stack.addWidget(widget)

        self.footer = QLabel()
        self.footer.setContentsMargins(12, 6, 12, 8)
        self.footer.setTextFormat(Qt.RichText)
        self.footer.setStyleSheet("color: palette(placeholder-text);")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.stack, 1)
        layout.addWidget(self.footer)

        bindings = (
            (("Space", "Escape"), self.hide),
            (("Right", "Down"), lambda: self.step(1)),
            (("Left", "Up"), lambda: self.step(-1)),
            (("Return", "Enter"), self.open_external),
            (("K", "P"), self.media.toggle_play),
            (("L",), lambda: self.media.seek(5000)),
            (("J",), lambda: self.media.seek(-5000)),
            (("M",), self.media.toggle_mute),
        )
        for keys, handler in bindings:
            for key in keys:
                shortcut = QShortcut(QKeySequence(key), self)
                shortcut.setContext(Qt.WindowShortcut)
                shortcut.activated.connect(handler)

    def open_paths(self, paths, nav_handle=None):
        self.paths = [p for p in paths if os.path.exists(p)]
        if not self.paths:
            return
        self.index = 0
        self.nav_handle = nav_handle
        self.nav_items = None
        self._load(self.paths[0], present=True)

    def step(self, delta):
        """Moves through the selection, or through the folder when a single file is selected."""
        if len(self.paths) > 1:
            self.index = (self.index + delta) % len(self.paths)
            self._load(self.paths[self.index])
            return
        if self.nav_items is None:
            self.nav_items = self._navigation_items()
        if not self.nav_items:
            return
        current = self.paths[0]
        i = self.nav_items.index(current) if current in self.nav_items else -1
        self.paths = [self.nav_items[(i + delta) % len(self.nav_items)]]
        self._load(self.paths[0])

    def _navigation_items(self):
        if self.nav_handle is not None:
            items = DolphinReader.items_in_view_order(self.nav_handle)
            if items:
                return items
        if not self.paths:
            return []
        folder = os.path.dirname(self.paths[0])
        try:
            names = [n for n in os.listdir(folder) if not n.startswith(".")]
        except OSError:
            return []
        paths = (os.path.join(folder, n) for n in names)
        return sorted(paths, key=lambda p: (not os.path.isdir(p), os.path.basename(p).lower()))

    def open_external(self):
        if self.paths:
            Gio.AppInfo.launch_default_for_uri(QUrl.fromLocalFile(self.paths[self.index]).toString(), None)
            self.hide()

    def _fit_video(self, dims):
        screen = screen_size(self)
        size = fit_within(dims, QSize(int(screen.width() * 0.8), int(screen.height() * 0.8) - 80))
        self.resize(max(size.width(), 480), size.height() + 80)

    def _reset(self):
        self.media.stop()
        self.image.clear_media()
        self.pdf_doc.close()
        self.text.clear()
        self.markdown.clear()

    def _load(self, path, present=False):
        self._reset()
        info = QFileInfo(path)
        mime = MIME_DB.mimeTypeForFile(path)
        mime_name = mime.name()
        icon = QIcon.fromTheme(mime.iconName(), QIcon.fromTheme(mime.genericIconName()))
        screen = screen_size(self)
        size = QSize(960, 680)
        extra = ""

        if info.isDir():
            listing, count = self._dir_listing(path)
            self.text.setPlainText(listing)
            self.stack.setCurrentWidget(self.text)
            extra = f"{count} items"
        elif mime_name.startswith("image/") and (dims := self.image.load(path)) is not None:
            self.stack.setCurrentWidget(self.image)
            extra = f"{dims.width()} x {dims.height()}"
            if dims.isValid():
                fitted = fit_within(dims, QSize(int(screen.width() * 0.8), int(screen.height() * 0.8) - 40))
                size = QSize(max(fitted.width(), 420), max(fitted.height(), 300) + 40)
        elif mime_name.startswith(("video/", "audio/")):
            is_video = mime_name.startswith("video/")
            self.media.load(path, is_video, icon)
            self.stack.setCurrentWidget(self.media)
            if not is_video:
                size = QSize(520, 360)
        elif mime_name == "application/pdf":
            self.pdf_doc.load(path)
            self.stack.setCurrentWidget(self.pdf)
            extra = f"{self.pdf_doc.pageCount()} pages"
            size = QSize(820, int(screen.height() * 0.85))
        elif mime_name in ("text/markdown", "text/x-markdown"):
            self.markdown.setMarkdown(self._read_text(path))
            self.stack.setCurrentWidget(self.markdown)
            size = QSize(820, int(screen.height() * 0.8))
        elif self._is_text(path, mime):
            self.text.setPlainText(self._read_text(path))
            self.stack.setCurrentWidget(self.text)
            size = QSize(900, int(screen.height() * 0.8))
        elif (listing := self._archive_listing(path, mime_name)) is not None:
            self.text.setPlainText(listing)
            self.stack.setCurrentWidget(self.text)
        else:
            modified = datetime.fromtimestamp(info.lastModified().toSecsSinceEpoch()).strftime("%d %b %Y, %H:%M")
            self.info.load(
                icon,
                f"<h3>{html.escape(info.fileName())}</h3>{html.escape(mime.comment())}<br>"
                f"{human_size(info.size())}<br>Modified {modified}",
            )
            self.stack.setCurrentWidget(self.info)
            size = QSize(520, 420)

        self._update_footer(info, mime, extra)
        self.setWindowTitle(f"{info.fileName()} - QuickPeek")

        if present or not self.isVisible():
            self.resize(size)
            self.show()
            self.raise_()
            self.activateWindow()
            if self.activator is not None and QApplication.platformName() == "wayland":
                self.activator.activate()

    def _update_footer(self, info, mime, extra):
        position = f"  ({self.index + 1}/{len(self.paths)})" if len(self.paths) > 1 else ""
        parts = [f"<b>{html.escape(info.fileName())}</b>{position}", html.escape(mime.comment())]
        if not info.isDir():
            parts.append(human_size(info.size()))
        if extra:
            parts.append(extra)
        self.footer.setText("  ·  ".join(parts))

    @staticmethod
    def _is_text(path, mime):
        if mime.inherits("text/plain") or mime.name() in EXTRA_TEXT_MIMES:
            return True
        if mime.name() in ("application/octet-stream", "application/x-zerosize"):
            try:
                with open(path, "rb") as f:
                    return b"\0" not in f.read(8192)
            except OSError:
                return False
        return False

    @staticmethod
    def _read_text(path):
        try:
            with open(path, "rb") as f:
                data = f.read(TEXT_LIMIT + 1)
        except OSError as e:
            return f"Cannot read file: {e}"
        text = data[:TEXT_LIMIT].decode("utf-8", errors="replace")
        if len(data) > TEXT_LIMIT:
            text += "\n\n[... truncated, press Enter to open the full file ...]"
        return text

    @staticmethod
    def _dir_listing(path):
        try:
            entries = sorted(os.scandir(path), key=lambda e: (not e.is_dir(), e.name.lower()))
        except OSError as e:
            return f"Cannot list folder: {e}", 0
        lines = []
        for entry in entries[:LIST_LIMIT]:
            if entry.is_dir():
                lines.append(f"{entry.name}/")
                continue
            try:
                lines.append(f"{entry.name}    {human_size(entry.stat().st_size)}")
            except OSError:
                lines.append(entry.name)
        if len(entries) > LIST_LIMIT:
            lines.append(f"... and {len(entries) - LIST_LIMIT} more")
        return "\n".join(lines) or "(empty folder)", len(entries)

    @staticmethod
    def _archive_listing(path, mime_name):
        try:
            if zipfile.is_zipfile(path):
                with zipfile.ZipFile(path) as archive:
                    members = archive.infolist()
                    total = len(members)
                    lines = [f"{m.filename}    {human_size(m.file_size)}" for m in members[:LIST_LIMIT]]
            elif "tar" in mime_name or tarfile.is_tarfile(path):
                lines, total = [], 0
                with tarfile.open(path) as archive:
                    for member in archive:
                        total += 1
                        if total <= LIST_LIMIT:
                            size = f"    {human_size(member.size)}" if member.isfile() else "/"
                            lines.append(f"{member.name}{size}")
            else:
                return None
        except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError):
            return None
        if total > LIST_LIMIT:
            lines.append(f"... and {total - LIST_LIMIT} more")
        return f"{total} entries\n\n" + "\n".join(lines)

    def hideEvent(self, event):
        self._reset()
        super().hideEvent(event)


class Daemon:
    def __init__(self, bus):
        self.bus = bus
        self.reader = DolphinReader()
        self.view = Previewer(KWinActivator(bus))
        self._enable_accessibility()
        self._export()
        self._register_shortcut()

    def _enable_accessibility(self):
        try:
            dbus_call(
                self.bus,
                "org.a11y.Bus",
                "/org/a11y/bus",
                "org.freedesktop.DBus.Properties",
                "Set",
                "(ssv)",
                ("org.a11y.Status", "IsEnabled", GLib.Variant("b", True)),
            )
        except GLib.Error as e:
            print(f"quickpeek: could not enable the accessibility bus: {e.message}", file=sys.stderr)

    def _export(self):
        node = Gio.DBusNodeInfo.new_for_xml(IFACE_XML)
        self.bus.register_object_with_closures2(OBJ_PATH, node.interfaces[0], self._on_method, None, None)

    def _on_method(self, _conn, _sender, _path, _iface, method, params, invocation):
        if method == "Toggle":
            QTimer.singleShot(0, self.toggle)
        elif method == "Show":
            paths = [os.path.abspath(p) for p in params.unpack()[0]]
            QTimer.singleShot(0, lambda: self.view.open_paths(paths))
        invocation.return_value(None)

    def _register_shortcut(self):
        def kga(method, sig, args):
            dbus_call(self.bus, "org.kde.kglobalaccel", "/kglobalaccel", "org.kde.KGlobalAccel", method, sig, args)

        keys = [([DEFAULT_SHORTCUT, 0, 0, 0],)]
        try:
            kga("doRegister", "(as)", (SHORTCUT_ID,))
            kga("setShortcutKeys", "(asa(ai)u)", (SHORTCUT_ID, keys, KGA_IS_DEFAULT | KGA_NO_AUTOLOADING))
            # Autoloading keeps a shortcut the user changed in System Settings.
            kga("setShortcutKeys", "(asa(ai)u)", (SHORTCUT_ID, keys, KGA_SET_PRESENT))
        except GLib.Error as e:
            print(f"quickpeek: could not register the global shortcut: {e.message}", file=sys.stderr)
            return
        self.bus.signal_subscribe(
            "org.kde.kglobalaccel",
            "org.kde.kglobalaccel.Component",
            "globalShortcutPressed",
            f"/component/{APP_ID}",
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_shortcut,
            None,
        )

    def _on_shortcut(self, _conn, _sender, _path, _iface, _signal, params, _data):
        component, action, _timestamp = params.unpack()
        if component == APP_ID and action == "toggle":
            QTimer.singleShot(0, self.toggle)

    def toggle(self):
        if self.view.isVisible() and self.view.isActiveWindow():
            self.view.hide()
            return
        result = self.reader.selection()
        if result is None:
            self.view.hide()
            return
        selected, handle = result
        self.view.open_paths(selected, handle)


def send_to_daemon(method, sig=None, args=None):
    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    dbus_call(bus, BUS_NAME, OBJ_PATH, BUS_NAME, method, sig, args, timeout=3000)


def run_daemon():
    app = QApplication(sys.argv)
    app.setApplicationName("QuickPeek")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName(APP_ID)
    app.setQuitOnLastWindowClosed(False)

    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    do_not_queue, primary_owner, already_owner = 4, 1, 4
    reply = dbus_call(
        bus,
        "org.freedesktop.DBus",
        "/org/freedesktop/DBus",
        "org.freedesktop.DBus",
        "RequestName",
        "(su)",
        (BUS_NAME, do_not_queue),
    )
    if reply.unpack()[0] not in (primary_owner, already_owner):
        print("quickpeek: already running", file=sys.stderr)
        return 1

    daemon = Daemon(bus)  # noqa: F841 (kept alive for the event loop)
    return app.exec()


def main():
    parser = argparse.ArgumentParser(
        prog="quickpeek",
        description="Quick Look style previews for Dolphin. With no arguments, runs the daemon.",
    )
    parser.add_argument("--toggle", action="store_true", help="preview the Dolphin selection, as the shortcut does")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("files", nargs="*", help="files to preview through the running daemon")
    args = parser.parse_args()

    if not args.toggle and not args.files:
        return run_daemon()
    try:
        if args.toggle:
            send_to_daemon("Toggle")
        else:
            send_to_daemon("Show", "(as)", ([os.path.abspath(p) for p in args.files],))
    except GLib.Error as e:
        print(f"quickpeek: the daemon is not running ({e.message})", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
