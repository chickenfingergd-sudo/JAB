"""Find and launch desktop apps from their .desktop files."""

from __future__ import annotations

import configparser
import difflib
import json
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

FIELD_CODE = re.compile(r"%[fFuUdDnNickvm]")


@dataclass
class DesktopApp:
    id: str  # e.g. "brave-browser.desktop"
    name: str
    exec: str
    path: Path
    generic_name: str = ""
    keywords: list[str] = field(default_factory=list)
    terminal: bool = False
    workdir: str = ""
    no_display: bool = False
    wm_class: str = ""

    def command(self) -> list[str]:
        cmd = FIELD_CODE.sub("", self.exec).replace("%%", "%")
        return shlex.split(cmd)

    @property
    def binary(self) -> str:
        parts = self.command()
        if parts and parts[0] == "env":  # Exec=env FOO=1 app
            parts = [p for p in parts[1:] if "=" not in p]
        if parts and parts[0] == "flatpak" and "run" in parts:
            return parts[-1]
        return os.path.basename(parts[0]) if parts else ""


def application_dirs() -> list[Path]:
    home = Path.home()
    data_home = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    dirs = [data_home] + [Path(d) for d in data_dirs.split(":") if d]
    dirs += [
        data_home / "flatpak" / "exports" / "share",
        Path("/var/lib/flatpak/exports/share"),
    ]
    seen: list[Path] = []
    for d in dirs:
        apps = d / "applications"
        if apps not in seen:
            seen.append(apps)
    return seen


def parse_desktop_file(path: Path, app_id: str) -> DesktopApp | None:
    parser = configparser.RawConfigParser(interpolation=None, strict=False)
    parser.optionxform = str  # keep key case
    try:
        parser.read(path, encoding="utf-8")
    except (configparser.Error, UnicodeDecodeError, OSError):
        return None
    if not parser.has_section("Desktop Entry"):
        return None
    e = parser["Desktop Entry"]
    if e.get("Type", "Application") != "Application":
        return None
    if e.get("Hidden", "false").lower() == "true":
        return None
    name, exec_ = e.get("Name"), e.get("Exec")
    if not name or not exec_:
        return None
    return DesktopApp(
        id=app_id,
        name=name,
        exec=exec_,
        path=path,
        generic_name=e.get("GenericName", ""),
        keywords=[k for k in e.get("Keywords", "").split(";") if k],
        terminal=e.get("Terminal", "false").lower() == "true",
        workdir=e.get("Path", ""),
        no_display=e.get("NoDisplay", "false").lower() == "true",
        wm_class=e.get("StartupWMClass", ""),
    )


def load_apps(dirs: list[Path] | None = None) -> list[DesktopApp]:
    """Earlier dirs win, like the XDG spec (your ~/.local overrides /usr)."""
    found: dict[str, DesktopApp] = {}
    for d in dirs or application_dirs():
        if not d.is_dir():
            continue
        for path in sorted(d.rglob("*.desktop")):
            app_id = str(path.relative_to(d)).replace("/", "-")
            if app_id in found:
                continue
            app = parse_desktop_file(path, app_id)
            if app:
                found[app_id] = app
    return list(found.values())


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", text.lower()).strip()


def _score(query: str, app: DesktopApp) -> float:
    q = _norm(query)
    if not q:
        return 0.0
    qwords = set(q.split())
    name = _norm(app.name)
    stem = _norm(app.id.removesuffix(".desktop").replace("-", " ").replace(".", " "))
    candidates = [name, stem, _norm(app.binary), _norm(app.generic_name)]
    best = 0.0
    for i, cand in enumerate(candidates):
        if not cand:
            continue
        weight = 1.0 if i < 3 else 0.8  # generic names ("Web Browser") count a bit less
        if q == cand:
            s = 1.0
        elif qwords <= set(cand.split()):
            s = 0.92
        elif cand.startswith(q) or q in cand:
            s = 0.85
        else:
            s = difflib.SequenceMatcher(None, q, cand).ratio() * 0.9
        best = max(best, s * weight)
    if any(_norm(k) == q for k in app.keywords):
        best = max(best, 0.75)
    if app.no_display:
        best *= 0.7  # hidden helper entries rarely what you want
    return best


def find_app(query: str, apps: list[DesktopApp], aliases: dict[str, str] | None = None,
             threshold: float = 0.6) -> DesktopApp | None:
    q = _norm(query)
    if aliases:
        q = _norm(aliases.get(q, q))
    for app in apps:  # an exact desktop file id wins
        if _norm(app.id.removesuffix(".desktop")) == q:
            return app
    scored = sorted(((_score(q, a), a) for a in apps), key=lambda t: t[0], reverse=True)
    if scored and scored[0][0] >= threshold:
        return scored[0][1]
    return None


def detect_terminal(preferred: str = "") -> str | None:
    for term in [preferred, os.environ.get("TERMINAL", ""), "foot", "alacritty", "kitty",
                 "ghostty", "wezterm", "konsole", "gnome-terminal", "xterm"]:
        if term and shutil.which(term):
            return term
    return None


def spawn(argv: list[str], cwd: str | None = None) -> None:
    """Start a program fully detached from JAB.

    Under niri we ask the compositor to spawn it, so the app is not a child of
    the JAB service and survives JAB restarting. Otherwise we use a transient
    systemd scope, then plain fork as a last resort.
    """
    devnull = subprocess.DEVNULL
    env = niri_env() if cwd is None else None
    if env is not None:
        subprocess.run(["niri", "msg", "action", "spawn", "--", *argv],
                       stdout=devnull, stderr=devnull, check=False, timeout=5, env=env)
        return
    if shutil.which("systemd-run") and os.environ.get("XDG_RUNTIME_DIR"):
        argv = ["systemd-run", "--user", "--scope", "--collect", "--quiet", *argv]
    subprocess.Popen(argv, cwd=cwd or None, stdin=devnull, stdout=devnull, stderr=devnull,
                     start_new_session=True)


def terminal_argv(term: str, argv: list[str]) -> list[str]:
    """How each terminal wants the program it should run."""
    name = os.path.basename(term)
    if name in ("kitty", "foot", "footclient"):
        return [term, *argv]
    if name == "wezterm":
        return [term, "start", "--", *argv]
    if name in ("gnome-terminal", "kgx", "ptyxis"):
        return [term, "--", *argv]
    return [term, "-e", *argv]  # alacritty, ghostty, konsole, xterm, ...


def launch(app: DesktopApp, terminal: str = "") -> None:
    argv = app.command()
    if app.terminal:
        term = detect_terminal(terminal)
        if term:
            argv = terminal_argv(term, argv)
    spawn(argv, cwd=app.workdir or None)


def open_terminal(terminal: str = "", command: str = "") -> str | None:
    """Open a terminal, optionally running a shell command in it. The terminal stays open
    afterwards, at your normal shell, so you can see the output. Returns the terminal used."""
    term = detect_terminal(terminal)
    if not term:
        return None
    if not command:
        spawn([term])
        return term
    shell = os.environ.get("SHELL") or "/bin/sh"
    spawn(terminal_argv(term, [shell, "-c", f"{command}; exec {shell}"]))
    return term


def niri_env() -> dict | None:
    """Environment for talking to niri. Finds its socket even if the service didn't inherit it."""
    if not shutil.which("niri"):
        return None
    env = dict(os.environ)
    if not env.get("NIRI_SOCKET"):
        runtime = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
        socks = sorted(runtime.glob("niri.*.sock"), key=lambda p: p.stat().st_mtime)
        if not socks:
            return None
        env["NIRI_SOCKET"] = str(socks[-1])
    return env


def niri_windows() -> list[dict] | None:
    """Open windows from niri, or None when niri isn't available."""
    env = niri_env()
    if env is None:
        return None
    try:
        out = subprocess.run(["niri", "msg", "--json", "windows"], capture_output=True,
                             text=True, timeout=5, check=True, env=env).stdout
        return json.loads(out)
    except (subprocess.SubprocessError, OSError, ValueError):
        return None


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def window_ids_for(app: DesktopApp, windows: list[dict]) -> list[int]:
    """Windows whose Wayland app_id belongs to this app (brave-browser, org.gnome.Nautilus...)."""
    stem = app.id.removesuffix(".desktop")
    names = {_key(stem), _key(stem.rsplit(".", 1)[-1]), _key(app.wm_class), _key(app.binary),
             _key(app.name)} - {""}
    hits = [w for w in windows
            if _key(w.get("app_id")) in names or _key((w.get("app_id") or "").rsplit(".", 1)[-1])
            in names]
    return _with_same_process(hits, windows)


def _with_same_process(hits: list[dict], windows: list[dict]) -> list[int]:
    """Add other windows of the same process, e.g. Spotify's extra "Chromium-browser" window."""
    pids = {w.get("pid") for w in hits} - {None}
    return [w["id"] for w in windows if w in hits or (w.get("pid") in pids)]


def window_ids_named(query: str, windows: list[dict]) -> list[int]:
    """Fallback for apps without a matching .desktop file: match the spoken name to the app_id,
    or to the exact window title (e.g. "cava" running in a terminal)."""
    q = _key(query)
    if not q:
        return []
    hits = [w for w in windows if q in _key(w.get("app_id"))]
    if hits:
        return _with_same_process(hits, windows)
    return [w["id"] for w in windows if _key(w.get("title")) == q]


def close_windows(ids: list[int]) -> int:
    closed = 0
    for wid in ids:
        r = subprocess.run(["niri", "msg", "action", "close-window", "--id", str(wid)],
                           capture_output=True, timeout=5, check=False, env=niri_env())
        closed += r.returncode == 0
    return closed


def close(app: DesktopApp) -> bool:
    """Close an app. Under niri this closes its windows like clicking X (the app can still ask
    to save your work). Elsewhere, or if it has no windows, it asks the process to quit."""
    windows = niri_windows()
    if windows is not None:
        ids = window_ids_for(app, windows)
        if ids:
            return close_windows(ids) > 0
    name = app.binary
    if not name:
        return False
    r = subprocess.run(["pkill", "-TERM", "-x", name[:15]], check=False)
    return r.returncode == 0
