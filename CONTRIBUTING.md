# Contributing to QuickPeek

Thanks for wanting to help. QuickPeek is a single Python file on purpose, so it stays easy to read and hack on.

## Reporting bugs

Open an issue with:

- What you did, what you expected, and what happened
- Your distro, Plasma, Dolphin and Qt versions, and whether you use Wayland or X11
- The daemon's output, if any. Run it in a terminal to see it:

  ```sh
  pkill -f '.local/bin/quickpeek'
  quickpeek
  ```

For a file that does not preview correctly, mention its type (`file --mime-type yourfile`). Please do not attach private files.

## Development setup

```sh
git clone https://github.com/callmegautam/quickpeek.git
cd quickpeek
pkill -f '.local/bin/quickpeek'   # stop the installed daemon, if any
python3 quickpeek.py              # run the daemon from the checkout
```

In another terminal, `python3 quickpeek.py some-file` previews a file through it. Only one daemon can run at a time because it owns the D-Bus name.

When you are done, `./install.sh` puts your version in place and restarts it.

## Code style

- Format and lint with [Ruff](https://docs.astral.sh/ruff/) (configured in `pyproject.toml`):

  ```sh
  ruff format .
  ruff check .
  ```

- Check the installer with `shellcheck install.sh`.
- Add comments only where the reason behind the code is not obvious, such as a Wayland or KDE workaround.
- Keep it dependency light: Qt (PySide6), PyGObject and the standard library. Anything else stays optional.

CI runs the same checks on every push and pull request.

## Pull requests

1. Fork the repo and create a branch from `main`.
2. Keep each pull request focused on one change.
3. Test it by hand: preview at least one image, a video, a PDF, a text file and a folder from Dolphin with the shortcut, and check that `Space` closes the preview.
4. Use [Conventional Commits](https://www.conventionalcommits.org/) for commit messages, for example `feat: preview epub files` or `fix: keep focus on the first preview`.

## Ideas

Some things that would be nice to have:

- Packaging for AUR and Flatpak

## Releasing

Bump the version in `quickpeek.py`, `pyproject.toml` and `quickpeek.spec`, add a `%changelog` entry, then push a `vX.Y.Z` tag.
