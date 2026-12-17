#!/usr/bin/env python3
"""ki-modus: free the graphics card for local AI on a KDE Plasma (Wayland) desktop.

`ki-modus an` stops the Plasma shell (panels, desktop, tray) and other services, closes the apps you list, opens a
terminal with your command (e.g. Claude Code) and a small control window. `ki-modus aus` brings everything back.
KWin keeps running, so windows stay usable. See README.md.
"""
from __future__ import annotations

import argparse
import json
import locale
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

APP_ID = "ki-modus"
CONFIG = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / APP_ID / "config.toml"
RUNTIME = Path(os.environ.get("XDG_RUNTIME_DIR", f"/tmp/{APP_ID}-{os.getuid()}")) / APP_ID
STATE = RUNTIME / "state.json"
WINDOW_PID = RUNTIME / "window.pid"

DEFAULTS = {
    "workdir": "~",
    "terminal": "konsole --workdir {workdir} -e {command}",
    "command": "claude",
    # stopped in the mode, started again after it (only those that were running)
    "services": ["plasma-plasmashell.service", "plasma-krunner.service"],
    # closed in the mode; `start` brings one back afterwards (left out: it stays closed)
    "apps": [
        {"name": "Claude Desktop", "match": "/usr/lib/claude-desktop/claude-desktop", "start": "gtk-launch com.anthropic.Claude"},
        {"name": "Google Chrome", "match": "/opt/google/chrome/chrome"},
        {"name": "Firefox", "match": "/usr/lib/firefox/firefox"},
        {"name": "Discord", "match": "/opt/discord/Discord"},
        {"name": "Signal", "match": "/usr/lib/signal-desktop/signal-desktop"},
        {"name": "Slack", "match": "/usr/lib/slack/slack"},
    ],
    "close_timeout": 10,
    # besides `apps`: close everything else that holds memory on the graphics card, except these (names as
    # `ki-modus status` shows them, or program names); they are remembered and reopened afterwards
    "close_all_gpu": True,
    "keep": ["KWin", "Xwayland", "Konsole", "konsole", "alacritty", "D&D Studio", "ComfyUI", "ollama", "Steam"],
    # closed, but not reopened afterwards (dialogs and the like)
    "no_reopen": ["zenity", "kdialog"],
    # commands run when the mode turns on and off (e.g. an app's own switch for drawing without the graphics card)
    "on_enter": [],
    "on_leave": [],
}

TEXTS = {
    "de": {
        "title": "KI-Modus",
        "state_on": "Die Grafikkarte gehört der KI",
        "state_off": "KI-Modus ist aus",
        "since": "Seit {min} Minuten.",
        "off_hint": "Der Desktop läuft wie immer. So viel belegen die Programme gerade:",
        "closed_list": "Geschlossen und danach wieder da: {names}.",
        "free": "{free} GB frei",
        "h_load": "Last", "h_clock": "Takt", "h_temp": "Temperatur", "h_power": "Leistung",
        "d_temps": "GPU-Rand {edge} °C, Grafikspeicher {mem} °C", "d_memclock": "Speichertakt {mhz} MHz",
        "d_cap": "Leistungsgrenze {w} W", "d_ram": "Arbeitsspeicher {used} von {total} GB",
        "back": "Zurück zur normalen Welt",
        "turn_on": "KI-Modus einschalten",
        "terminal": "Terminal öffnen",
        "card": "Grafikkarte: {used:.1f} von {total:.1f} GB belegt, {free:.1f} GB frei",
        "hint": "Meta+Strg+K oder `ki-modus aus` im Terminal holen den Desktop auch zurück.",
        "close_q": "Zurück zur normalen Welt?",
        "close_info": "Nein lässt den KI-Modus an; `ki-modus` öffnet dieses Fenster wieder.",
        "on": "KI-Modus an",
        "off": "KI-Modus aus, die normale Welt ist zurück",
        "already": "KI-Modus ist schon an",
        "not_on": "KI-Modus ist nicht an",
        "stopped": "gestoppt",
        "closed": "geschlossen",
        "still_running": "läuft noch (nicht beendet)",
        "started": "gestartet",
        "not_started": "konnte nicht gestartet werden",
        "plan_title": "KI-Modus würde:", "plan_stop": "stoppen", "plan_close": "schließen",
        "plan_back": "kommt danach zurück", "plan_keep": "behalten",
        "free_now": "Grafikkarte frei: {free:.1f} GB von {total:.1f} GB",
        "banner": "KI-Modus: zurück zur normalen Welt mit Meta+Strg+K, dem Knopf im Steuerfenster oder `ki-modus aus`.",
    },
    "en": {
        "title": "AI mode",
        "state_on": "The graphics card belongs to the AI",
        "state_off": "AI mode is off",
        "since": "For {min} minutes.",
        "off_hint": "The desktop runs as usual. This is what the programs hold right now:",
        "closed_list": "Closed, and back afterwards: {names}.",
        "free": "{free} GB free",
        "h_load": "Load", "h_clock": "Clock", "h_temp": "Temperature", "h_power": "Power",
        "d_temps": "GPU edge {edge} °C, video memory {mem} °C", "d_memclock": "memory clock {mhz} MHz",
        "d_cap": "power limit {w} W", "d_ram": "RAM {used} of {total} GB",
        "back": "Back to the normal desktop",
        "turn_on": "Turn AI mode on",
        "terminal": "Open a terminal",
        "card": "Graphics card: {used:.1f} of {total:.1f} GB in use, {free:.1f} GB free",
        "hint": "Meta+Ctrl+K or `ki-modus aus` in a terminal bring the desktop back too.",
        "close_q": "Back to the normal desktop?",
        "close_info": "No keeps AI mode on; `ki-modus` opens this window again.",
        "on": "AI mode on",
        "off": "AI mode off, the normal desktop is back",
        "already": "AI mode is already on",
        "not_on": "AI mode is not on",
        "stopped": "stopped",
        "closed": "closed",
        "still_running": "still running (did not quit)",
        "started": "started",
        "not_started": "could not be started",
        "plan_title": "AI mode would:", "plan_stop": "stop", "plan_close": "close",
        "plan_back": "comes back afterwards", "plan_keep": "keep",
        "free_now": "Graphics card free: {free:.1f} GB of {total:.1f} GB",
        "banner": "AI mode: back to the normal desktop with Meta+Ctrl+K, the button in the control window or `ki-modus aus`.",
    },
}


def lang() -> str:
    loc = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or locale.getlocale()[0] or ""
    return "de" if loc.lower().startswith("de") else "en"


def t(key: str, **kw) -> str:
    return TEXTS[lang()][key].format(**kw)


# ---------------------------------------------------------------- configuration

@dataclass
class App:
    name: str
    match: str
    start: str = ""


@dataclass
class Config:
    workdir: str
    terminal: str
    command: str
    services: list[str]
    apps: list[App] = field(default_factory=list)
    close_timeout: float = 10
    close_all_gpu: bool = True
    keep: list[str] = field(default_factory=list)
    no_reopen: list[str] = field(default_factory=list)
    on_enter: list[str] = field(default_factory=list)
    on_leave: list[str] = field(default_factory=list)


def load_config(path: Path = CONFIG) -> Config:
    data = dict(DEFAULTS)
    if path.exists():
        with path.open("rb") as f:
            data.update(tomllib.load(f))
    apps = [App(name=a.get("name") or a["match"], match=a["match"], start=a.get("start", "")) for a in data["apps"]]
    return Config(workdir=str(Path(data["workdir"]).expanduser()), terminal=data["terminal"], command=data["command"],
                  services=list(data["services"]), apps=apps, close_timeout=float(data["close_timeout"]),
                  close_all_gpu=bool(data["close_all_gpu"]), keep=list(data["keep"]),
                  no_reopen=list(data["no_reopen"]), on_enter=list(data["on_enter"]),
                  on_leave=list(data["on_leave"]))


# ---------------------------------------------------------------- processes

def _argv(pid: int, proc: Path) -> list[str]:
    try:
        raw = (proc / str(pid) / "cmdline").read_bytes()
    except OSError:
        return []
    return [a.decode(errors="replace") for a in raw.split(b"\0") if a]


def _ppid(pid: int, proc: Path) -> int:
    try:
        stat = (proc / str(pid) / "stat").read_text()
        return int(stat.rsplit(")", 1)[1].split()[1])
    except (OSError, IndexError, ValueError):
        return 0


def _ancestors(pid: int, proc: Path) -> set[int]:
    seen = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        pid = _ppid(pid, proc)
    return seen


def find_roots(match: str, proc: Path = Path("/proc"), me: int | None = None) -> list[int]:
    """Pids whose program (argv[0]) is `match`, or ends in `/match` or contains it as a path part, without the
    children of another match (an app's helper processes end with it) and never this process or its parents."""
    me = os.getpid() if me is None else me
    skip = _ancestors(me, proc)
    hits = set()
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid in skip:
            continue
        argv = _argv(pid, proc)
        if argv and (argv[0] == match or argv[0].endswith("/" + match.lstrip("/")) or ("/" in match and match in argv[0])):
            hits.add(pid)
    return sorted(p for p in hits if _ppid(p, proc) not in hits)


def close_app(app: App, timeout: float) -> str:
    """SIGTERM to the app's root processes, the way a session logout closes it. Returns 'closed', 'still' or ''."""
    roots = find_roots(app.match)
    if not roots:
        return ""
    for pid in roots:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not any(Path(f"/proc/{p}").exists() for p in roots):
            return "closed"
        time.sleep(0.25)
    return "still"


def prog_name(argv: list[str]) -> str:
    # Electron and Chrome helpers rewrite their whole command line into argv[0]
    return Path(argv[0].split(" --", 1)[0]).name if argv else ""


def _environ(pid: int, proc: Path) -> dict[str, str]:
    try:
        raw = (proc / str(pid) / "environ").read_bytes()
    except OSError:
        return {}
    out = {}
    for item in raw.split(b"\0"):
        k, sep, v = item.decode(errors="replace").partition("=")
        if sep:
            out[k] = v
    return out


def reopen_spec(pid: int, proc: Path = Path("/proc")) -> dict:
    """How to start this process again: an AppImage by its file (its mount point is gone once it quits), a Flatpak
    by its id, anything else by its command line, in its working folder."""
    argv, env = _argv(pid, proc), _environ(pid, proc)
    try:
        cwd = os.readlink(proc / str(pid) / "cwd")
    except OSError:
        cwd = str(Path.home())
    if env.get("APPIMAGE"):
        argv = [env["APPIMAGE"], *argv[1:]]
    elif env.get("FLATPAK_ID"):
        argv = ["flatpak", "run", env["FLATPAK_ID"]]
    return {"argv": argv, "cwd": cwd}


def gpu_roots(cfg: Config, proc: Path = Path("/proc"), me: int | None = None,
              pdev: str | None = None) -> list[tuple[int, str]]:
    """(pid, name) of every program that holds memory on the card, except `keep`, this process and its parents:
    the topmost process of its program (a helper's parent with the same program name), so the app quits whole."""
    me = os.getpid() if me is None else me
    skip = _ancestors(me, proc)
    uid = os.getuid()
    keep = {k.lower() for k in cfg.keep}
    roots: dict[int, str] = {}
    for _mib, name, pid in vram_users(proc, pdev):
        argv = _argv(pid, proc)
        prog = prog_name(argv)
        if pid in skip or name.lower() in keep or prog.lower() in keep:
            continue
        try:
            if (proc / str(pid)).stat().st_uid != uid:
                continue
        except OSError:
            continue
        root = pid
        while True:
            parent = _ppid(root, proc)
            if parent <= 1 or parent in skip or prog_name(_argv(parent, proc)) != prog:
                break
            root = parent
        roots[root] = name
    return sorted(roots.items())


def terminate(pids: list[int], timeout: float) -> list[int]:
    """SIGTERM, then wait; returns the pids still running after `timeout`."""
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
    end = time.monotonic() + timeout
    left = list(pids)
    while left and time.monotonic() < end:
        time.sleep(0.25)
        left = [p for p in left if Path(f"/proc/{p}").exists()]
    return left


def detach(cmd: str | list[str], cwd: str | None = None) -> None:
    argv = shlex.split(cmd) if isinstance(cmd, str) else cmd
    subprocess.Popen(argv, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


# ---------------------------------------------------------------- services

def service_active(unit: str) -> bool:
    return subprocess.run(["systemctl", "--user", "is-active", "--quiet", unit]).returncode == 0


def service(action: str, unit: str) -> None:
    subprocess.run(["systemctl", "--user", action, unit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# ---------------------------------------------------------------- graphics card

def card_dir(drm: Path = Path("/sys/class/drm")) -> Path | None:
    """The card with the most VRAM (the dedicated one beside an iGPU)."""
    best, size = None, -1
    for d in drm.glob("card[0-9]*/device"):
        try:
            total = int((d / "mem_info_vram_total").read_text())
        except (OSError, ValueError):
            continue
        if total > size:
            best, size = d, total
    return best


def card_memory() -> tuple[float, float] | None:
    d = card_dir()
    if not d:
        return None
    gb = 1024 ** 3
    return int((d / "mem_info_vram_used").read_text()) / gb, int((d / "mem_info_vram_total").read_text()) / gb


NICE_NAMES = {
    "plasmashell": "Plasma", "krunner": "KRunner", "kwin_wayland": "KWin", "claude-desktop": "Claude Desktop",
    "chrome": "Chrome", "firefox": "Firefox", "sunshine": "Sunshine", "dnd-studio": "D&D Studio",
    "konsole": "Konsole", "steam": "Steam", "Discord": "Discord", "signal-desktop": "Signal",
}


def vram_users(proc: Path = Path("/proc"), pdev: str | None = None) -> list[tuple[int, str, int]]:
    """(MiB, name, pid) per process: drm-total-vram of its DRM clients, each client counted once. The
    drm-resident-vram of a compositor's clients counts shared buffers again and again, drm-total-vram does not."""
    if pdev is None:
        d = card_dir()
        pdev = d.resolve().name if d else ""
    clients: dict[str, tuple[int, int]] = {}
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            fds = list((entry / "fdinfo").iterdir())
        except OSError:
            continue
        for f in fds:
            try:
                text = f.read_text()
            except OSError:
                continue
            cid = re.search(r"^drm-client-id:\s+(\d+)", text, re.M)
            vram = re.search(r"^drm-total-vram:\s+(\d+)", text, re.M)
            dev = re.search(r"^drm-pdev:\s+(\S+)", text, re.M)
            if cid and vram and (not pdev or (dev and dev.group(1) == pdev)):
                clients[cid.group(1)] = (int(entry.name), int(vram.group(1)) // 1024)
    per: dict[int, int] = {}
    for pid, mib in clients.values():
        per[pid] = per.get(pid, 0) + mib
    out = []
    for pid, mib in per.items():
        argv = _argv(pid, proc)
        name = prog_name(argv) or str(pid)
        if name.startswith("python") and len(argv) > 1:
            name = f"{name} {Path(argv[1]).name}"
        try:
            if "comfyui" in os.readlink(proc / str(pid) / "cwd").lower():
                name = "ComfyUI"
        except OSError:
            pass
        name = NICE_NAMES.get(name, name)
        out.append((mib, name, pid))
    return sorted(out, reverse=True)


def _read(path: Path, scale: float = 1.0) -> float | None:
    try:
        return int(path.read_text().split()[0]) / scale
    except (OSError, ValueError, IndexError):
        return None


def _hwmon(device: Path) -> Path | None:
    return next(iter(sorted(device.glob("hwmon/hwmon*"))), None)


def _temps(hw: Path | None) -> dict[str, float]:
    out = {}
    if hw:
        for label in hw.glob("temp*_label"):
            v = _read(hw / label.name.replace("_label", "_input"), 1000)
            if v is not None:
                out[label.read_text().strip()] = v
    return out


_cpu_last: list[int] = []


def _max_mhz() -> tuple[float, float]:
    """Highest GPU core clock (pp_dpm_sclk) and CPU clock, for the bars."""
    gpu = 3000.0
    d = card_dir()
    if d:
        try:
            gpu = max(float(re.search(r"(\d+)\s*Mhz", l, re.I).group(1))
                      for l in (d / "pp_dpm_sclk").read_text().splitlines() if re.search(r"\d+\s*Mhz", l, re.I))
        except (OSError, ValueError):
            pass
    cpu = _read(Path("/sys/devices/system/cpu/cpu0/cpufreq/cpuinfo_max_freq"), 1000) or 5000.0
    return gpu, cpu


GPU_MAX_MHZ, CPU_MAX_MHZ = _max_mhz()


def cpu_load() -> float | None:
    """CPU load in % since the last call (None on the first)."""
    global _cpu_last
    try:
        vals = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    except (OSError, ValueError):
        return None
    last, _cpu_last = _cpu_last, vals
    if not last:
        return None
    idle = (vals[3] + vals[4]) - (last[3] + last[4])
    total = sum(vals) - sum(last)
    return 100.0 * (1 - idle / total) if total > 0 else None


def metrics() -> dict:
    """GPU (load, clocks, temperatures, power, fan), CPU (load, clock, temperature) and RAM, from sysfs and /proc."""
    m: dict = {}
    d = card_dir()
    if d:
        hw = _hwmon(d)
        m["gpu_load"] = _read(d / "gpu_busy_percent")
        if hw:
            m["gpu_clock"] = _read(hw / "freq1_input", 1e6)
            m["mem_clock"] = _read(hw / "freq2_input", 1e6)
            m["gpu_power"] = _read(hw / "power1_average", 1e6) or _read(hw / "power1_input", 1e6)
            m["gpu_power_cap"] = _read(hw / "power1_cap", 1e6)
            m["gpu_fan"] = _read(hw / "fan1_input")
        m["gpu_temps"] = _temps(hw)
    m["cpu_load"] = cpu_load()
    freqs = [f for f in (_read(p, 1e3) for p in Path("/sys/devices/system/cpu").glob("cpu[0-9]*/cpufreq/scaling_cur_freq"))
             if f]
    m["cpu_clock"] = sum(freqs) / len(freqs) if freqs else None
    for hw in Path("/sys/class/hwmon").glob("hwmon*"):
        try:
            name = (hw / "name").read_text().strip()
        except OSError:
            continue
        if name in ("k10temp", "coretemp", "zenpower"):
            t_ = _temps(hw)
            m["cpu_temp"] = t_.get("Tctl") or t_.get("Package id 0") or t_.get("Tdie") or next(iter(t_.values()), None)
            break
    try:
        info = {k: int(v.split()[0]) for k, v in (l.split(":", 1) for l in Path("/proc/meminfo").read_text().splitlines())}
        m["ram_total"] = info["MemTotal"] / 1024 ** 2
        m["ram_used"] = (info["MemTotal"] - info["MemAvailable"]) / 1024 ** 2
    except (OSError, KeyError, ValueError):
        pass
    return m


# ---------------------------------------------------------------- the mode

def read_state() -> dict | None:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return None


def is_on() -> bool:
    return read_state() is not None


def say(msg: str) -> None:
    print(msg, flush=True)


def notify(msg: str) -> None:
    subprocess.run(["notify-send", "-a", t("title"), "-i", "ki-modus", t("title"), msg],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def turn_on(cfg: Config, window: bool = True) -> int:
    if is_on():
        say(t("already"))
        if window:
            open_window()
        return 0
    if in_stopped_service(cfg):
        # started from the desktop icon: this process may sit in plasmashell's cgroup, and stopping that unit
        # would stop us half way. Go on in a scope of our own.
        detach(["systemd-run", "--user", "--scope", "--quiet", "--collect", sys.executable,
                str(Path(__file__).resolve()), "an"] + ([] if window else ["--kein-fenster"]))
        return 0
    RUNTIME.mkdir(parents=True, exist_ok=True)
    state = {"services": [], "apps": [], "reopen": [], "since": time.time()}
    # written first: a crash half way still leaves a way back
    STATE.write_text(json.dumps(state))
    for app in cfg.apps:
        res = close_app(app, cfg.close_timeout)
        if res:
            state["apps"].append({"name": app.name, "start": app.start})
            say(f"  {app.name}: {t('closed') if res == 'closed' else t('still_running')}")
    STATE.write_text(json.dumps(state))
    for unit in cfg.services:
        if service_active(unit):
            service("stop", unit)
            state["services"].append(unit)
            say(f"  {unit}: {t('stopped')}")
    STATE.write_text(json.dumps(state))
    if cfg.close_all_gpu:
        roots = gpu_roots(cfg)
        specs = {pid: (name, reopen_spec(pid)) for pid, name in roots}
        left = terminate([pid for pid, _ in roots], cfg.close_timeout)
        no_reopen = {n.lower() for n in cfg.no_reopen}
        for pid, (name, spec) in specs.items():
            say(f"  {name}: {t('still_running') if pid in left else t('closed')}")
            if pid not in left and name.lower() not in no_reopen and prog_name(spec["argv"]).lower() not in no_reopen:
                state["reopen"].append({"name": name, **spec})
    STATE.write_text(json.dumps(state))
    for cmd in cfg.on_enter:
        run_hook(cmd)
    detach(terminal_cmd(cfg), cwd=cfg.workdir)
    if window:
        open_window()
    mem = card_memory()
    say(t("on"))
    if mem:
        say(t("free_now", free=mem[1] - mem[0], total=mem[1]))
    return 0


def terminal_cmd(cfg: Config) -> str:
    """The terminal line: it prints how to get back, then runs the command (a shell stays when it ends)."""
    script = f"printf '%s\\n\\n' {shlex.quote(t('banner'))}; {cfg.command}; exec ${{SHELL:-sh}}"
    return cfg.terminal.format(workdir=shlex.quote(cfg.workdir), command=f"sh -c {shlex.quote(script)}")


def turn_off(cfg: Config) -> int:
    state = read_state()
    if state is None:
        say(t("not_on"))
        return 0
    for unit in state.get("services", []):
        service("start", unit)
        say(f"  {unit}: {t('started')}")
    for app in state.get("apps", []):
        if app.get("start") and not find_roots_by_name(cfg, app["name"]):
            detach(app["start"])
            say(f"  {app['name']}: {t('started')}")
    running = {tuple(_argv(int(p.name), Path("/proc"))[:1]) for p in Path("/proc").iterdir() if p.name.isdigit()}
    for item in state.get("reopen", []):
        argv = item.get("argv") or []
        # an app that came back by itself (or through its `start`) is not started twice
        if not argv or (argv[0],) in running:
            continue
        cwd = item.get("cwd") if Path(item.get("cwd") or "/nonexistent").is_dir() else str(Path.home())
        try:
            detach(argv, cwd=cwd)
            say(f"  {item['name']}: {t('started')}")
        except OSError:
            say(f"  {item['name']}: {t('not_started')}")
    STATE.unlink(missing_ok=True)
    for cmd in cfg.on_leave:
        run_hook(cmd)
    close_window()
    say(t("off"))
    notify(t("off"))
    return 0


def run_hook(cmd: str) -> None:
    """An on_enter / on_leave command, detached; ~ and $VARS are expanded."""
    try:
        detach([os.path.expandvars(os.path.expanduser(a)) for a in shlex.split(cmd)])
        say(f"  {cmd}: {t('started')}")
    except OSError:
        say(f"  {cmd}: {t('not_started')}")


def in_stopped_service(cfg: Config) -> bool:
    """Whether this process runs inside one of the units the mode stops (its cgroup names the unit)."""
    try:
        cg = Path("/proc/self/cgroup").read_text()
    except OSError:
        return False
    return any(f"/{unit}" in cg for unit in cfg.services)


def find_roots_by_name(cfg: Config, name: str) -> list[int]:
    for app in cfg.apps:
        if app.name == name:
            return find_roots(app.match)
    return []


# ---------------------------------------------------------------- control window

def open_window() -> None:
    try:
        pid = int(WINDOW_PID.read_text())
        if Path(f"/proc/{pid}").exists():
            return
    except (OSError, ValueError):
        pass
    detach([sys.executable, str(Path(__file__).resolve()), "fenster"])


def close_window() -> None:
    try:
        pid = int(WINDOW_PID.read_text())
        if pid != os.getpid():
            os.kill(pid, signal.SIGTERM)
    except (OSError, ValueError):
        pass
    WINDOW_PID.unlink(missing_ok=True)


# Platinengrün und Kupfer: the colours of a graphics card's board and traces
PALETTE = {
    "board": "#18231f", "panel": "#1f2d28", "line": "#30443c", "text": "#e3ebe4", "muted": "#8fa398",
    "copper": "#d39a3c", "copper_hi": "#e6ae50", "warm": "#e3b548", "hot": "#f06a5a",
}
# who holds the card: the AI's own programs in copper, everything else in cool, quiet tones
AI_NAMES = {"ComfyUI", "ollama", "D&D Studio"}
OTHER_COLORS = ["#7f9db3", "#a593c9", "#6fa99a", "#b3a07f", "#8d8f9e", "#c0899b", "#6f8fbf"]
DISPLAY_FONT = "Fira Sans Condensed"

STYLE = f"""
QWidget#root {{ background: {PALETTE['board']}; }}
QLabel {{ color: {PALETTE['text']}; font-size: 10pt; }}
QLabel#state {{ font-family: '{DISPLAY_FONT}'; font-size: 20pt; font-weight: 600; }}
QLabel#since, QLabel#muted, QLabel#hint, QLabel#head {{ color: {PALETTE['muted']}; }}
QLabel#hint {{ font-size: 9pt; }}
QLabel#head {{ font-size: 9pt; }}
QLabel#num {{ font-family: '{DISPLAY_FONT}'; font-size: 13pt; font-weight: 500; }}
QLabel#num[level="warm"] {{ color: {PALETTE['warm']}; }}
QLabel#num[level="hot"] {{ color: {PALETTE['hot']}; }}
QLabel#row {{ font-family: '{DISPLAY_FONT}'; font-size: 11pt; font-weight: 600; color: {PALETTE['muted']}; }}
QLabel#free {{ font-family: '{DISPLAY_FONT}'; font-size: 13pt; font-weight: 600; }}
QLabel#legend {{ font-size: 9pt; }}
QFrame#rule {{ background: {PALETTE['line']}; max-height: 1px; min-height: 1px; border: none; }}
QPushButton {{ color: {PALETTE['text']}; background: transparent; border: 1px solid {PALETTE['line']};
  border-radius: 6px; padding: 9px 14px; font-size: 10pt; }}
QPushButton:hover {{ border-color: {PALETTE['muted']}; }}
QPushButton:focus {{ border-color: {PALETTE['copper_hi']}; }}
QPushButton#back {{ background: {PALETTE['copper']}; border: none; color: #1a130a; font-weight: 700; }}
QPushButton#back:hover {{ background: {PALETTE['copper_hi']}; }}
QPushButton#back:focus {{ border: 2px solid {PALETTE['text']}; }}
"""


def num(x: float | None, digits: int = 0, unit: str = "") -> str:
    """A number in the reader's style (a decimal comma in German), or a dash."""
    if x is None:
        return "–"
    s = f"{x:.{digits}f}"
    if lang() == "de":
        s = s.replace(".", ",")
    return f"{s} {unit}".strip()


def owner_colors(users: list[tuple[int, str, int]]) -> dict[str, str]:
    colors, i = {}, 0
    for _mib, name, _pid in users:
        if name in colors:
            continue
        if name in AI_NAMES:
            colors[name] = PALETTE["copper"]
        else:
            colors[name] = OTHER_COLORS[i % len(OTHER_COLORS)]
            i += 1
    return colors


def build_window(cfg: Config, on_back, on_terminal):
    """The control window: the state as a sentence, the card's memory as a module of 1-GB cells filled by who holds
    them, a small table of GPU and CPU readings, and the way back. Qt Widgets and QPainter draw on the CPU into
    shared memory (wl_shm on Wayland): no VRAM, only OpenGL or Qt Quick would take some."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QPainter, QPen
    from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QSizePolicy,
                                   QVBoxLayout, QWidget)

    class Module(QWidget):
        """16 cells for 16 GB: each filled left to right in the colour of the program that holds it."""

        def __init__(self):
            super().__init__()
            self.total_gb, self.parts, self.used_gb = 16.0, [], 0.0
            self.setMinimumHeight(64)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        def set(self, total_gb, used_gb, parts):
            self.total_gb, self.used_gb, self.parts = total_gb, used_gb, parts
            self.update()

        def paintEvent(self, _ev):
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            cells = max(1, round(self.total_gb))
            rows = 2 if cells >= 12 else 1
            cols = -(-cells // rows)
            gap, contact = 5.0, 4.0
            w = (self.width() - gap * (cols - 1)) / cols
            h = (self.height() - contact - gap * (rows - 1)) / rows
            # the owners' memory laid end to end, then the rest of the used memory (driver, small users) in grey
            spans, pos = [], 0.0
            for gb, color in self.parts:
                spans.append((pos, pos + gb, QColor(color)))
                pos += gb
            if self.used_gb > pos:
                spans.append((pos, self.used_gb, QColor(PALETTE["line"]).lighter(150)))
            for i in range(cells):
                r, c = divmod(i, cols)
                x, y = c * (w + gap), r * (h + gap)
                p.setPen(QPen(QColor(PALETTE["line"]), 1.2))
                p.setBrush(QColor(PALETTE["panel"]))
                p.drawRoundedRect(QRectF(x, y, w, h).adjusted(0.6, 0.6, -0.6, -0.6), 3, 3)
                for a, b, color in spans:
                    lo, hi = max(a, i), min(b, i + 1)
                    if hi <= lo:
                        continue
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(color)
                    p.drawRoundedRect(QRectF(x + (lo - i) * w, y, (hi - lo) * w, h).adjusted(2, 2, -2, -2), 2, 2)
            # the gold contacts along the bottom edge of the module
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(PALETTE["copper"]).darker(150))
            y = self.height() - contact + 1
            n = cols * 3
            step = self.width() / n
            for k in range(n):
                p.drawRect(QRectF(k * step + step * 0.25, y, step * 0.5, contact - 1))
            p.end()

    win = QWidget()
    win.setObjectName("root")
    win.setWindowTitle(t("title"))
    win.setStyleSheet(STYLE)
    lay = QVBoxLayout(win)
    lay.setContentsMargins(22, 20, 22, 18)
    lay.setSpacing(10)

    state = QLabel(objectName="state")
    since = QLabel(objectName="since")
    since.setWordWrap(True)
    lay.addWidget(state)
    lay.addWidget(since)
    lay.addSpacing(6)

    module = Module()
    lay.addWidget(module)
    under = QHBoxLayout()
    legend = QGridLayout()
    legend.setHorizontalSpacing(8)
    legend.setVerticalSpacing(2)
    entries = []
    for i in range(8):
        sw, nm, gb = QLabel(objectName="legend"), QLabel(objectName="legend"), QLabel(objectName="legend")
        gb.setAlignment(Qt.AlignmentFlag.AlignRight)
        r, c = i % 4, (i // 4) * 4
        legend.addWidget(sw, r, c)
        legend.addWidget(nm, r, c + 1)
        legend.addWidget(gb, r, c + 2)
        entries.append((sw, nm, gb))
    legend.setColumnMinimumWidth(3, 22)
    for col in (1, 5):
        legend.setColumnStretch(col, 1)
    for sw, _nm, _gb in entries:
        sw.setFixedWidth(12)
    free = QLabel(objectName="free")
    free.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
    under.addLayout(legend, 1)
    under.addSpacing(12)
    under.addWidget(free, 0, Qt.AlignmentFlag.AlignTop)
    lay.addLayout(under)

    rule = QFrame(objectName="rule")
    lay.addSpacing(4)
    lay.addWidget(rule)

    table = QGridLayout()
    table.setHorizontalSpacing(18)
    table.setVerticalSpacing(4)
    heads = ["", t("h_load"), t("h_clock"), t("h_temp"), t("h_power")]
    for c, h in enumerate(heads):
        lbl = QLabel(h, objectName="head")
        lbl.setAlignment(Qt.AlignmentFlag.AlignRight if c else Qt.AlignmentFlag.AlignLeft)
        table.addWidget(lbl, 0, c)
    cells = {}
    for r, row in enumerate(["gpu", "cpu"], start=1):
        table.addWidget(QLabel(row.upper(), objectName="row"), r, 0)
        for c, col in enumerate(["load", "clock", "temp", "power"], start=1):
            v = QLabel("–", objectName="num")
            v.setAlignment(Qt.AlignmentFlag.AlignRight)
            table.addWidget(v, r, c)
            cells[(row, col)] = v
    table.setColumnStretch(0, 1)
    lay.addLayout(table)
    detail = QLabel(objectName="hint")
    detail.setWordWrap(True)
    lay.addWidget(detail)

    rule2 = QFrame(objectName="rule")
    lay.addSpacing(4)
    lay.addWidget(rule2)

    buttons = QHBoxLayout()
    back = QPushButton(t("back"), objectName="back")
    term = QPushButton(t("terminal"))
    for b in (back, term):
        b.setCursor(Qt.CursorShape.PointingHandCursor)
    buttons.addWidget(back, 1)
    buttons.addWidget(term)
    lay.addLayout(buttons)
    hint = QLabel(t("hint"), objectName="hint")
    hint.setWordWrap(True)
    lay.addWidget(hint)

    back.clicked.connect(on_back)
    term.clicked.connect(on_terminal)

    def setnum(key, text, level=""):
        v = cells[key]
        v.setText(text)
        v.setProperty("level", level)
        v.style().unpolish(v)
        v.style().polish(v)

    def heat(c, warm, hotc):
        return "hot" if c is not None and c >= hotc else "warm" if c is not None and c >= warm else ""

    def refresh() -> None:
        st = read_state()
        state.setText(t("state_on") if st else t("state_off"))
        parts_txt = []
        if st:
            mins = int((time.time() - st.get("since", time.time())) // 60)
            parts_txt.append(t("since", min=mins))
            names = [a["name"] for a in st.get("apps", [])] + [r["name"] for r in st.get("reopen", [])]
            if names:
                parts_txt.append(t("closed_list", names=", ".join(dict.fromkeys(names))))
        else:
            parts_txt.append(t("off_hint"))
        since.setText(" ".join(parts_txt))

        mem = card_memory()
        users = [u for u in vram_users() if u[0] >= 20]
        colors = owner_colors(users)
        if mem:
            used, total = mem
            module.set(total, used, [(mib / 1024, colors[name]) for mib, name, _ in users])
            free.setText(t("free", free=num(total - used, 1)))
        for i, (sw, nm, gb) in enumerate(entries):
            shown = i < len(users)
            for w_ in (sw, nm, gb):
                w_.setVisible(shown)
            if shown:
                mib, name, _ = users[i]
                sw.setText("■")
                sw.setStyleSheet(f"color: {colors[name]};")
                nm.setText(name)
                gb.setText(num(mib / 1024, 1))
        back.setText(t("back") if st else t("turn_on"))

        m = metrics()
        temps = m.get("gpu_temps") or {}
        jt = temps.get("junction") or temps.get("edge")
        setnum(("gpu", "load"), num(m.get("gpu_load"), 0, "%"))
        setnum(("gpu", "clock"), num(m.get("gpu_clock"), 0, "MHz"))
        setnum(("gpu", "temp"), num(jt, 0, "°C"), heat(jt, 85, 100))
        setnum(("gpu", "power"), num(m.get("gpu_power"), 0, "W"))
        setnum(("cpu", "load"), num(m.get("cpu_load"), 0, "%"))
        cc = m.get("cpu_clock")
        setnum(("cpu", "clock"), num(cc / 1000 if cc else None, 2, "GHz"))
        ct = m.get("cpu_temp")
        setnum(("cpu", "temp"), num(ct, 0, "°C"), heat(ct, 80, 90))
        setnum(("cpu", "power"), "")
        bits = []
        if temps.get("edge") is not None and temps.get("mem") is not None:
            bits.append(t("d_temps", edge=num(temps["edge"]), mem=num(temps["mem"])))
        if m.get("mem_clock"):
            bits.append(t("d_memclock", mhz=num(m["mem_clock"])))
        if m.get("gpu_power_cap"):
            bits.append(t("d_cap", w=num(m["gpu_power_cap"])))
        if m.get("ram_used") is not None:
            bits.append(t("d_ram", used=num(m["ram_used"], 1), total=num(m["ram_total"])))
        detail.setText(", ".join(bits) + "." if bits else "")

    cpu_load()  # primes the CPU counters, the first refresh then has a load
    time.sleep(0.2)
    win.setMinimumWidth(520)
    return win, refresh


def run_window(cfg: Config, preview: str | None = None) -> int:
    if preview:
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    os.environ.setdefault("QT_QUICK_BACKEND", "software")
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication, QMessageBox

    app = QApplication(sys.argv)
    app.setApplicationName(APP_ID)
    app.setDesktopFileName(APP_ID)
    app.setWindowIcon(QIcon.fromTheme("ki-modus", QIcon.fromTheme("utilities-system-monitor")))
    leaving = {"done": False}

    def go_back() -> None:
        if not is_on():
            # the window opened while the mode is off: its button turns the mode on (in its own process, which
            # opens the terminal; this window stays and shows the new state)
            detach([sys.executable, str(Path(__file__).resolve()), "an", "--kein-fenster"])
            return
        leaving["done"] = True
        WINDOW_PID.unlink(missing_ok=True)
        turn_off(cfg)
        app.quit()

    win, refresh = build_window(cfg, go_back, lambda: detach(terminal_cmd(cfg), cwd=cfg.workdir))
    refresh()
    if preview:
        win.adjustSize()
        win.grab().save(preview)
        return 0

    RUNTIME.mkdir(parents=True, exist_ok=True)
    WINDOW_PID.write_text(str(os.getpid()))

    def close_event(ev) -> None:
        if leaving["done"] or not is_on():
            ev.accept()
            return
        box = QMessageBox(QMessageBox.Icon.Question, t("title"), t("close_q"),
                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, win)
        box.setInformativeText(t("close_info"))
        if box.exec() == QMessageBox.StandardButton.Yes:
            go_back()
        ev.accept()

    win.closeEvent = close_event
    signal.signal(signal.SIGTERM, lambda *_: (leaving.update(done=True), app.quit()))
    timer = QTimer(win)
    timer.timeout.connect(refresh)
    timer.start(2000)
    # Python handles SIGTERM only between Qt events: tick
    QTimer(win, timeout=lambda: None).start(500)
    win.show()
    rc = app.exec()
    try:
        if int(WINDOW_PID.read_text()) == os.getpid():
            WINDOW_PID.unlink()
    except (OSError, ValueError):
        pass
    return rc


# ---------------------------------------------------------------- command line

def status() -> int:
    state = read_state()
    say(t("on") if state else t("not_on"))
    mem = card_memory()
    if mem:
        say(t("card", used=mem[0], total=mem[1], free=mem[1] - mem[0]))
    for mib, name, pid in vram_users()[:10]:
        if mib >= 20:
            say(f"  {mib/1024:5.2f} GB  {name} ({pid})")
    return 0


def plan(cfg: Config) -> int:
    """What `an` would do, without doing it."""
    say(t("plan_title"))
    for unit in cfg.services:
        if service_active(unit):
            say(f"  {t('plan_stop')}: {unit}")
    for app in cfg.apps:
        if find_roots(app.match):
            say(f"  {t('plan_close')}: {app.name}" + (f"  ({t('plan_back')})" if app.start else ""))
    if cfg.close_all_gpu:
        named = {r for a in cfg.apps for r in find_roots(a.match)}
        for pid, name in gpu_roots(cfg):
            try:
                cg = Path(f"/proc/{pid}/cgroup").read_text()
            except OSError:
                cg = ""
            # a stopped service takes its processes with it
            if pid not in named and not any(f"/{u}" in cg for u in cfg.services):
                say(f"  {t('plan_close')}: {name}  ({t('plan_back')})")
    say(f"  {t('plan_keep')}: {', '.join(cfg.keep)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog=APP_ID, description=__doc__.splitlines()[0])
    p.add_argument("action", nargs="?", default="umschalten",
                   choices=["an", "aus", "umschalten", "status", "plan", "fenster", "on", "off", "toggle"],
                   help="an/on, aus/off, umschalten/toggle (default), status, plan (what `an` would close), fenster")
    p.add_argument("--kein-fenster", action="store_true", help="turn on without the control window")
    p.add_argument("--vorschau", metavar="PNG", help="with fenster: render the window off screen into a PNG")
    a = p.parse_args(argv)
    if a.action != "fenster":
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # `ki-modus status | head` ends quietly
    cfg = load_config()
    action = {"on": "an", "off": "aus", "toggle": "umschalten"}.get(a.action, a.action)
    if action == "umschalten":
        action = "aus" if is_on() else "an"
    if action == "an":
        return turn_on(cfg, window=not a.kein_fenster)
    if action == "aus":
        return turn_off(cfg)
    if action == "plan":
        return plan(cfg)
    if action == "fenster":
        return run_window(cfg, preview=a.vorschau)
    return status()


if __name__ == "__main__":
    sys.exit(main())
