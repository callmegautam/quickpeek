# QuickPeek

Quick Look style previews for [Dolphin](https://apps.kde.org/dolphin/) on KDE Plasma 6.

Select a file in Dolphin, press `Ctrl+Space`, and it opens instantly in a lightweight preview window. Press `Space` or `Esc` to close it. No need to wait for a full app like a video player or PDF reader to start.

## Features

- **Instant:** a small background daemon keeps the preview window warm, and reading Dolphin's selection takes about 60 ms.
- **Many formats:**

  | Type | Preview |
  | --- | --- |
  | Images, animated GIF/WebP | Fit to the window, sized to the image |
  | Video, audio | Starts playing right away, with a seek bar |
  | PDF | Scrollable pages |
  | Markdown | Rendered |
  | Office documents (odt, docx, xlsx, pptx, ...) | Converted to pages with LibreOffice, if installed |
  | Epub | The first chapters, with images |
  | Fonts | Specimen rendered from the file |
  | Text, code, config files | Monospace, first 512 KiB, highlighted with Pygments if installed |
  | Folders, zip, tar | Content listing |
  | Anything else | Icon, type, size, modified date |

- **Browse without closing:** arrow keys move to the next or previous file in Dolphin's order, or through the selection when several files are selected.
- **Plays well with Plasma:** the shortcut is a normal global shortcut you can change in System Settings, and it works on Wayland.

## Keys

| Key | Action |
| --- | --- |
| `Ctrl+Space` (in Dolphin) | Preview the selected file(s) |
| `Space`, `Esc`, `Ctrl+Space` | Close the preview |
| `Left` / `Right`, `Up` / `Down` | Previous / next file |
| `Enter` | Open in the default application |
| `K` or `P` | Play / pause |
| `J` / `L` | Seek back / forward 5 seconds |
| `M` | Mute |

## Requirements

- KDE Plasma 6 with Dolphin (Wayland or X11)
- Python 3.10+
- PySide6 with QtMultimedia and QtPdf
- PyGObject with the AT-SPI typelib

Optional: Pygments for syntax highlighting, LibreOffice for office documents.

On Fedora, for an install from source (the COPR package pulls these in itself):

```sh
sudo dnf install python3-pyside6 python3-gobject at-spi2-core python3-pygments
```

Video and audio playback uses Qt Multimedia's FFmpeg backend, so it can only play what your system FFmpeg can decode. Fedora's default `ffmpeg-free` cannot decode most H.264 videos (for example, the ones phones and WhatsApp produce). To fix that, swap in the full FFmpeg from [RPM Fusion](https://rpmfusion.org/):

```sh
sudo dnf swap ffmpeg-free ffmpeg --allowerasing
```

## Install

On Fedora, from COPR:

```sh
sudo dnf copr enable callmegautam/quickpeek
sudo dnf install quickpeek
```

The daemon starts at your next login. To start it right away, run `setsid -f quickpeek`. If you installed from source before, run `./install.sh --uninstall` first, because `~/.local/bin` takes precedence.

From source:

```sh
git clone https://github.com/callmegautam/quickpeek.git
cd quickpeek
./install.sh
```

The installer copies `quickpeek` to `~/.local/bin`, adds an autostart entry so the daemon runs at login, and starts it right away. To remove it:

```sh
./install.sh --uninstall
```

## Usage

The daemon is all you need: select a file in Dolphin and press `Ctrl+Space`. To use a different key, open System Settings > Keyboard > Shortcuts, find **QuickPeek**, and change it there.

The same binary also works from a terminal:

```sh
quickpeek                 # run the daemon (the installer does this for you)
quickpeek photo.jpg a.pdf # preview files through the running daemon
quickpeek --toggle        # do what the shortcut does
quickpeek --version
```

## How it works

Dolphin has no plugin API for reading the current selection, and it reserves plain `Space` for its own selection mode, so QuickPeek works from the outside:

1. **Shortcut:** the daemon registers a global shortcut with `kglobalaccel` over D-Bus and listens for presses.
2. **Selection:** it reads the focused Dolphin window's selection through the accessibility bus (AT-SPI). Dolphin's description of each file view contains the folder URL, in any UI language; the selected items give the file names. The daemon turns the accessibility bus on at startup.
3. **Preview:** a resident PySide6 window shows the file using Qt's image, multimedia, PDF and text widgets.
4. **Focus:** on Wayland, focus stealing prevention would leave the preview unfocused, so a tiny KWin script activates the window.

The daemon also exposes `dev.quickpeek.Daemon` on the session bus with `Toggle()` and `Show(as paths)` methods, which the command line uses.

## Limitations

- The default key is `Ctrl+Space` rather than plain `Space`, because Dolphin cannot hand plain `Space` to an external tool. It also means Dolphin's own `Ctrl+Space` (toggle selection of the current item) is taken over.
- Only local files are previewed; remote locations such as `sftp:/` or `smb:/` are skipped.
- Only the first 32 KiB of a source file is highlighted, to keep the window quick.

## Contributing

Bug reports and pull requests are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE)
