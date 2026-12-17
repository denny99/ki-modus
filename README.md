# ki-modus

**AI mode for a KDE Plasma desktop on Linux.** One click frees the graphics card for local AI (ComfyUI, Ollama, image
and video models): it stops the Plasma shell, closes the apps you list and opens a terminal with your command (Claude
Code by default) plus a small control window. One more click, or Meta+Ctrl+K, brings the normal desktop back.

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
- `[[apps]]`: apps closed in AI mode. `match` is the program path (argv[0]) or a part of it; `start` brings the app
  back afterwards. Apps get SIGTERM, the way a logout closes them; one that does not quit within `close_timeout`
  seconds is left running and reported.

See [`config.example.toml`](config.example.toml).

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

MIT
