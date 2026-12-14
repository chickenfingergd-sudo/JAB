"""Find and launch desktop apps from their .desktop files."""

from __future__ import annotations

import configparser
import difflib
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
    if cwd is None and os.environ.get("NIRI_SOCKET") and shutil.which("niri"):
        subprocess.run(["niri", "msg", "action", "spawn", "--", *argv],
                       stdout=devnull, stderr=devnull, check=False, timeout=5)
        return
    if shutil.which("systemd-run") and os.environ.get("XDG_RUNTIME_DIR"):
        argv = ["systemd-run", "--user", "--scope", "--collect", "--quiet", *argv]
    subprocess.Popen(argv, cwd=cwd or None, stdin=devnull, stdout=devnull, stderr=devnull,
                     start_new_session=True)


def launch(app: DesktopApp, terminal: str = "") -> None:
    argv = app.command()
    if app.terminal:
        term = detect_terminal(terminal)
        if term:
            argv = [term, "-e", *argv]
    spawn(argv, cwd=app.workdir or None)


def close(app: DesktopApp) -> bool:
    """Ask a running app to quit (SIGTERM by process name)."""
    name = app.binary
    if not name:
        return False
    r = subprocess.run(["pkill", "-TERM", "-x", name[:15]], check=False)
    return r.returncode == 0
