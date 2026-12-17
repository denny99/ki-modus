# ki-modus

**AI mode for a KDE Plasma desktop on Linux.** One click frees the graphics card for local AI (ComfyUI, Ollama, image
and video models): it stops the Plasma shell, closes every program that holds memory on the graphics card except the
ones you keep, and opens a terminal with your command (Claude Code by default) plus a small control window with the
card's memory, GPU and CPU load, clocks, temperatures and power. One more click, or Meta+Ctrl+K, brings the normal
desktop back, and every program it closed opens again.

![The control window](fenster-vorschau.png)

## Why

A 16 GB card running a 12.6 GB image model has little room to spare. On a Plasma 6 desktop the shell alone holds about
0.6 GB of VRAM, a Chromium or Electron app 0.2–0.4 GB each, a game streaming host 0.3 GB. What does not fit on the card
is offloaded and streamed every step, or the driver starts evicting buffers. AI mode gives that memory back while you
let the AI work, without logging out.

KWin keeps running, so every window you keep stays usable. Only the panels, the desktop, the tray and the apps in your
list go away, and come back afterwards.

## Use

| How | What |
|---|---|
| Desktop icon or app menu "KI-Modus" | toggles AI mode |
| Meta+Ctrl+K | toggles AI mode (after the next login) |
| `ki-modus an` / `ki-modus aus` | on / off (`on` / `off` work too) |
| `ki-modus status` | on or off, and what holds the card |
| `ki-modus plan` | what `an` would stop and close, without doing it |
| the control window's button | back to the normal desktop |

Closing the control window asks whether to leave AI mode; `ki-modus` opens it again. Logging out always ends AI mode,
because Plasma starts as usual at the next login.

The control window is drawn with Qt Widgets on the CPU into shared memory, so it uses no VRAM itself.

## Install

Needs Python 3.11+, PySide6 (`pacman -S pyside6`), systemd user units (Plasma 6 has them) and `notify-send`.

```bash
git clone https://github.com/denny99/ki-modus && cd ki-modus && ./install.sh
```

`install.sh` puts `ki-modus` in `~/.local/bin`, adds the app menu entry and a desktop icon, sets Meta+Ctrl+K
(`KI_MODUS_KEY` picks another) and copies `config.example.toml` to `~/.config/ki-modus/config.toml` once.

## Configure

`~/.config/ki-modus/config.toml`, every key optional:

- `workdir`, `command`, `terminal`: where the terminal opens and what runs in it.
- `services`: systemd user units stopped in AI mode and started again afterwards (only those that were running).
  Default: `plasma-plasmashell.service` and `plasma-krunner.service`.
- `close_all_gpu` (default on): close every program of yours that holds memory on the graphics card, except `keep`
  (names as `ki-modus status` shows them, or program names; default: KWin, Xwayland, Konsole, Alacritty, D&D Studio,
  ComfyUI, Ollama, Steam). Each is remembered with its command line and working folder (an AppImage by its file, a
  Flatpak by its id) and started again afterwards, except the programs in `no_reopen` (dialogs such as zenity).
- `on_enter`, `on_leave`: commands run when AI mode turns on and off, e.g. an app's own switch to draw without the
  graphics card (D&D Studio: `--ui-gpu=off` / `--ui-gpu=on`).
- `[[apps]]`: apps closed in AI mode by name, with a `start` command to bring them back (e.g. through their desktop
  file). Programs get SIGTERM, the way a logout closes them; one that does not quit within `close_timeout` seconds is
  left running and reported.

Started from the desktop icon, ki-modus may run inside the Plasma shell's own unit; it then moves into a scope of its
own first (`systemd-run --user --scope`), so stopping the shell does not stop it half way.

See [`config.example.toml`](config.example.toml).

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

MIT. The icon was painted with a local image model for this project and is under the same licence.
