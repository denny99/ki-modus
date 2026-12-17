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
}

TEXTS = {
    "de": {
        "title": "KI-Modus",
        "back": "Zurück zur normalen Welt",
        "terminal": "Terminal öffnen",
        "card": "Grafikkarte: {used:.1f} von {total:.1f} GB belegt, {free:.1f} GB frei",
        "users": "Wer belegt die Karte",
        "subtitle": "Die Grafikkarte gehört der KI",
        "card_title": "Grafikspeicher",
        "free": "{free:.1f} GB frei",
        "pill_on": "AN",
        "pill_off": "AUS",
        "hint": "Zurück auch mit Meta+Strg+K oder `ki-modus aus` im Terminal.",
        "close_q": "Zurück zur normalen Welt?",
        "close_info": "Nein lässt den KI-Modus an; `ki-modus` öffnet dieses Fenster wieder.",
        "on": "KI-Modus an",
        "off": "KI-Modus aus, normale Welt ist zurück",
        "already": "KI-Modus ist schon an",
        "not_on": "KI-Modus ist nicht an",
        "stopped": "gestoppt",
        "closed": "geschlossen",
        "still_running": "läuft noch (nicht beendet)",
        "started": "gestartet",
        "not_started": "konnte nicht gestartet werden",
        "perf": "Leistung",
        "plan_title": "KI-Modus würde:", "plan_stop": "stoppen", "plan_close": "schließen",
        "plan_back": "kommt danach zurück", "plan_keep": "behalten",
        "m_gpu_load": "GPU-LAST", "m_gpu_clock": "GPU-TAKT", "m_gpu_temp": "GPU-TEMP", "m_gpu_power": "GPU-LEISTUNG",
        "m_cpu_load": "CPU-LAST", "m_cpu_clock": "CPU-TAKT", "m_cpu_temp": "CPU-TEMP", "m_ram": "RAM",
        "m_mem": "Speicher {mhz:.0f} MHz", "m_avg": "Mittel aller Kerne",
        "closed_list": "Geschlossen, kommt danach zurück: {names}",
        "free_now": "Grafikkarte frei: {free:.1f} GB von {total:.1f} GB",
        "banner": "KI-Modus: zurück zur normalen Welt mit Meta+Strg+K, dem Knopf im Steuerfenster oder `ki-modus aus`.",
    },
    "en": {
        "title": "AI mode",
        "back": "Back to the normal desktop",
        "terminal": "Open a terminal",
        "card": "Graphics card: {used:.1f} of {total:.1f} GB in use, {free:.1f} GB free",
        "users": "What holds the card",
        "subtitle": "The graphics card belongs to the AI",
        "card_title": "Video memory",
        "free": "{free:.1f} GB free",
        "pill_on": "ON",
        "pill_off": "OFF",
        "hint": "Also back with Meta+Ctrl+K or `ki-modus aus` in a terminal.",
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
        "perf": "Performance",
        "plan_title": "AI mode would:", "plan_stop": "stop", "plan_close": "close",
        "plan_back": "comes back afterwards", "plan_keep": "keep",
        "m_gpu_load": "GPU LOAD", "m_gpu_clock": "GPU CLOCK", "m_gpu_temp": "GPU TEMP", "m_gpu_power": "GPU POWER",
        "m_cpu_load": "CPU LOAD", "m_cpu_clock": "CPU CLOCK", "m_cpu_temp": "CPU TEMP", "m_ram": "MEMORY",
        "m_mem": "memory {mhz:.0f} MHz", "m_avg": "average of all cores",
        "closed_list": "Closed, comes back afterwards: {names}",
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


def load_config(path: Path = CONFIG) -> Config:
    data = dict(DEFAULTS)
    if path.exists():
        with path.open("rb") as f:
            data.update(tomllib.load(f))
    apps = [App(name=a.get("name") or a["match"], match=a["match"], start=a.get("start", "")) for a in data["apps"]]
    return Config(workdir=str(Path(data["workdir"]).expanduser()), terminal=data["terminal"], command=data["command"],
                  services=list(data["services"]), apps=apps, close_timeout=float(data["close_timeout"]),
                  close_all_gpu=bool(data["close_all_gpu"]), keep=list(data["keep"]),
                  no_reopen=list(data["no_reopen"]))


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
    subprocess.run(["notify-send", "-a", t("title"), "-i", "utilities-system-monitor", t("title"), msg],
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
    close_window()
    say(t("off"))
    notify(t("off"))
    return 0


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


STYLE = """
QWidget#root { background: #17181d; }
QLabel { color: #e8e8ee; font-size: 10.5pt; }
QLabel#title { font-size: 17pt; font-weight: 700; }
QLabel#subtitle, QLabel#hint, QLabel#muted { color: #8b8d98; }
QLabel#hint { font-size: 9pt; }
QLabel#pill { background: #1f3b2c; color: #5fd38d; border-radius: 9px; padding: 2px 10px; font-weight: 700; font-size: 9pt; }
QLabel#pill[off="true"] { background: #2c2d33; color: #8b8d98; }
QLabel#big { font-size: 22pt; font-weight: 700; }
QFrame#card { background: #21232a; border-radius: 14px; }
QFrame#tile { background: #272a32; border-radius: 10px; }
QLabel#tileLabel { color: #8b8d98; font-size: 8.5pt; font-weight: 600; }
QLabel#tileValue { font-size: 14pt; font-weight: 700; }
QLabel#tileSub { color: #8b8d98; font-size: 8.5pt; }
QLabel#tileValue[level="warm"] { color: #f2b84b; }
QLabel#tileValue[level="hot"] { color: #ff6b6b; }
QProgressBar { background: #2d3039; border: none; border-radius: 6px; height: 12px; }
QProgressBar::chunk { border-radius: 6px;
  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7c5cff, stop:1 #3fa7ff); }
QProgressBar#small { border-radius: 3px; max-height: 6px; min-height: 6px; }
QProgressBar#small::chunk { border-radius: 3px; background: #5b6170; }
QPushButton { color: #e8e8ee; background: #2d3039; border: none; border-radius: 10px; padding: 10px 16px;
  font-size: 10.5pt; }
QPushButton:hover { background: #383c47; }
QPushButton#primary { font-weight: 700;
  background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7c5cff, stop:1 #3fa7ff); }
QPushButton#primary:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #8d71ff, stop:1 #5ab4ff); }
"""


def build_window(cfg: Config, on_back, on_terminal):
    """The control window's widgets; returns (window, refresh). Qt Widgets draw on the CPU into shared memory
    (wl_shm on Wayland): gradients, rounded cards and bars cost no VRAM, only OpenGL or Qt Quick would."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                                   QVBoxLayout, QWidget)

    win = QWidget()
    win.setObjectName("root")
    win.setWindowTitle(t("title"))
    win.setStyleSheet(STYLE)
    lay = QVBoxLayout(win)
    lay.setContentsMargins(20, 18, 20, 16)
    lay.setSpacing(14)

    head = QHBoxLayout()
    icon = QLabel()
    icon.setPixmap(QIcon.fromTheme("utilities-system-monitor").pixmap(40, 40))
    titles = QVBoxLayout()
    titles.setSpacing(0)
    title = QLabel(t("title"), objectName="title")
    subtitle = QLabel(t("subtitle"), objectName="subtitle")
    titles.addWidget(title)
    titles.addWidget(subtitle)
    pill = QLabel(objectName="pill")
    head.addWidget(icon)
    head.addSpacing(6)
    head.addLayout(titles, 1)
    head.addWidget(pill, 0, Qt.AlignmentFlag.AlignTop)
    lay.addLayout(head)

    card = QFrame(objectName="card")
    cl = QVBoxLayout(card)
    cl.setContentsMargins(16, 14, 16, 16)
    cl.setSpacing(8)
    row = QHBoxLayout()
    big = QLabel(objectName="big")
    free_lbl = QLabel(objectName="muted")
    row.addWidget(big)
    row.addStretch(1)
    row.addWidget(free_lbl, 0, Qt.AlignmentFlag.AlignBottom)
    bar = QProgressBar(textVisible=False, maximum=1000)
    cl.addWidget(QLabel(t("card_title"), objectName="muted"))
    cl.addLayout(row)
    cl.addWidget(bar)
    lay.addWidget(card)

    # performance: eight tiles in two rows, GPU on top, CPU and RAM below
    perf = QFrame(objectName="card")
    pl = QVBoxLayout(perf)
    pl.setContentsMargins(16, 14, 16, 16)
    pl.addWidget(QLabel(t("perf"), objectName="muted"))
    tiles_grid = QGridLayout()
    tiles_grid.setSpacing(8)
    pl.addLayout(tiles_grid)
    tiles = {}
    for i, key in enumerate(["gpu_load", "gpu_clock", "gpu_temp", "gpu_power",
                             "cpu_load", "cpu_clock", "cpu_temp", "ram"]):
        tile = QFrame(objectName="tile")
        tl = QVBoxLayout(tile)
        tl.setContentsMargins(10, 8, 10, 8)
        tl.setSpacing(1)
        label, value, sub = (QLabel(t(f"m_{key}"), objectName="tileLabel"), QLabel("–", objectName="tileValue"),
                             QLabel(objectName="tileSub"))
        mini = QProgressBar(textVisible=False, maximum=1000, objectName="small")
        for w in (label, value, sub, mini):
            tl.addWidget(w)
        tiles_grid.addWidget(tile, i // 4, i % 4)
        tiles[key] = (value, sub, mini)
    lay.addWidget(perf)

    users_card = QFrame(objectName="card")
    ul = QVBoxLayout(users_card)
    ul.setContentsMargins(16, 14, 16, 14)
    ul.addWidget(QLabel(t("users"), objectName="muted"))
    grid = QGridLayout()
    grid.setHorizontalSpacing(12)
    grid.setVerticalSpacing(6)
    grid.setColumnStretch(1, 1)
    ul.addLayout(grid)
    lay.addWidget(users_card)
    rows = []
    for i in range(7):
        name, sb, size = QLabel(), QProgressBar(textVisible=False, maximum=1000, objectName="small"), QLabel(objectName="muted")
        size.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        grid.addWidget(name, i, 0)
        grid.addWidget(sb, i, 1)
        grid.addWidget(size, i, 2)
        rows.append((name, sb, size))

    buttons = QHBoxLayout()
    term = QPushButton(t("terminal"))
    back = QPushButton(t("back"), objectName="primary")
    back.setCursor(Qt.CursorShape.PointingHandCursor)
    term.setCursor(Qt.CursorShape.PointingHandCursor)
    buttons.addWidget(term)
    buttons.addWidget(back, 1)
    lay.addLayout(buttons)
    closed_lbl = QLabel(objectName="hint")
    closed_lbl.setWordWrap(True)
    lay.addWidget(closed_lbl)
    hint = QLabel(t("hint"), objectName="hint")
    hint.setWordWrap(True)
    lay.addWidget(hint)

    back.clicked.connect(on_back)
    term.clicked.connect(on_terminal)

    def refresh() -> None:
        on = is_on()
        pill.setText(t("pill_on") if on else t("pill_off"))
        pill.setProperty("off", not on)
        pill.style().unpolish(pill)
        pill.style().polish(pill)
        mem = card_memory()
        if mem:
            used, total = mem
            big.setText(f"{used:.1f} / {total:.0f} GB")
            free_lbl.setText(t("free", free=total - used))
            bar.setValue(int(used / total * 1000))
        users = [u for u in vram_users() if u[0] >= 20][: len(rows)]
        top = max((u[0] for u in users), default=1)
        for i, (name, sb, size) in enumerate(rows):
            shown = i < len(users)
            for w in (name, sb, size):
                w.setVisible(shown)
            if shown:
                mib, label, _ = users[i]
                name.setText(label)
                sb.setValue(int(mib / top * 1000))
                size.setText(f"{mib / 1024:.2f} GB")

        m = metrics()
        temps = m.get("gpu_temps") or {}
        hot = temps.get("junction") or temps.get("edge")

        def put(key, value, sub, frac, level=""):
            v, s, b = tiles[key]
            v.setText(value)
            s.setText(sub)
            b.setValue(int(max(0.0, min(1.0, frac)) * 1000))
            v.setProperty("level", level)
            v.style().unpolish(v)
            v.style().polish(v)

        def heat(c, warm, hotc):
            return "hot" if c is not None and c >= hotc else "warm" if c is not None and c >= warm else ""

        dash = "–"
        g = m.get("gpu_load")
        put("gpu_load", f"{g:.0f} %" if g is not None else dash, "", (g or 0) / 100)
        gc, mc = m.get("gpu_clock"), m.get("mem_clock")
        put("gpu_clock", f"{gc:.0f} MHz" if gc else dash, t("m_mem", mhz=mc) if mc else "", (gc or 0) / GPU_MAX_MHZ)
        put("gpu_temp", f"{hot:.0f} °C" if hot is not None else dash,
            " · ".join(f"{k} {v:.0f}" for k, v in temps.items() if k != "junction"), (hot or 0) / 110,
            heat(hot, 85, 100))
        pw, cap = m.get("gpu_power"), m.get("gpu_power_cap")
        fan = m.get("gpu_fan")
        put("gpu_power", f"{pw:.0f} W" if pw is not None else dash,
            " · ".join(x for x in (f"/ {cap:.0f} W" if cap else "", f"{fan:.0f} rpm" if fan else "") if x),
            (pw or 0) / (cap or 1))
        c = m.get("cpu_load")
        put("cpu_load", f"{c:.0f} %" if c is not None else dash, "", (c or 0) / 100)
        cc = m.get("cpu_clock")
        put("cpu_clock", f"{cc / 1000:.2f} GHz" if cc else dash, t("m_avg"), (cc or 0) / CPU_MAX_MHZ)
        ct = m.get("cpu_temp")
        put("cpu_temp", f"{ct:.0f} °C" if ct is not None else dash, "", (ct or 0) / 100, heat(ct, 80, 90))
        ru, rt = m.get("ram_used"), m.get("ram_total")
        put("ram", f"{ru:.1f} GB" if ru is not None else dash, f"/ {rt:.0f} GB" if rt else "", (ru or 0) / (rt or 1))

        state = read_state() or {}
        names = [a["name"] for a in state.get("apps", [])] + [r["name"] for r in state.get("reopen", [])]
        closed_lbl.setVisible(bool(names))
        closed_lbl.setText(t("closed_list", names=", ".join(dict.fromkeys(names))))

    cpu_load()  # primes the CPU counters, the first refresh then has a load
    time.sleep(0.2)
    win.setMinimumWidth(560)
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
    app.setWindowIcon(QIcon.fromTheme("utilities-system-monitor"))
    leaving = {"done": False}

    def go_back() -> None:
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
