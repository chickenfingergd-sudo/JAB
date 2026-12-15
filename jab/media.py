"""Music and video control for Spotify, browsers and any MPRIS player, through playerctl."""

from __future__ import annotations

import shutil
import subprocess


def _ctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["playerctl", *args], capture_output=True, text=True, timeout=5,
                          check=False)


def available() -> bool:
    return shutil.which("playerctl") is not None


def pick_player() -> str | None:
    """The player you most likely mean: one that is playing, else a paused one.
    Spotify wins ties, since a browser tab can also show up as a player."""
    r = _ctl("-l")
    players = [p for p in r.stdout.split() if p] if r.returncode == 0 else []
    if not players:
        return None
    status = {p: _ctl("-p", p, "status").stdout.strip() for p in players}

    def rank(p: str):
        return ({"Playing": 0, "Paused": 1}.get(status[p], 2), "spotify" not in p.lower())

    return sorted(players, key=rank)[0]


def control(action: str) -> str | None:
    """Run next / previous / play / pause / play-pause on the right player.
    Returns the player's name, or None when nothing is playing."""
    player = pick_player()
    if not player:
        return None
    _ctl("-p", player, action)
    return player


def now_playing() -> str | None:
    player = pick_player()
    if not player:
        return None
    r = _ctl("-p", player, "metadata", "--format", "{{title}}|{{artist}}")
    title, _, artist = r.stdout.strip().partition("|")
    if not title:
        return None
    return f"{title} by {artist}" if artist else title


# --- Liking songs ------------------------------------------------------------------------
# Spotify's Web API only lets Premium accounts create the developer app it needs (since
# February 2026), so instead JAB presses Spotify's own "Like" shortcut (Alt+Shift+B) in the
# Spotify window, then puts your focus back. That shortcut toggles, so JAB keeps a list of the
# songs it liked to avoid un-liking one by accident.

# Shorter = less flicker, but too short and Spotify misses the shortcut. Set from config.
FOCUS_DELAY = 0.12

LIKE_KEYS = ["-M", "alt", "-M", "shift", "-k", "b", "-m", "shift", "-m", "alt"]


def _liked_file():
    from jab.config import data_dir

    return data_dir() / "liked-tracks.txt"


def _liked() -> set[str]:
    try:
        return set(_liked_file().read_text().split())
    except OSError:
        return set()


def _save_liked(ids: set[str]) -> None:
    f = _liked_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text("\n".join(sorted(ids)) + "\n")


def current_track_id(player: str) -> str:
    return _ctl("-p", player, "metadata", "mpris:trackid").stdout.strip()


def _press_like_in_spotify() -> str | None:
    """Returns None on success, or a short reason it couldn't."""
    import time

    from jab import apps

    if not (shutil.which("wtype") or shutil.which("ydotool")):
        return "I need wtype for that. Install it with pacman."
    env = apps.niri_env()
    windows = apps.niri_windows()
    if env is None or windows is None:
        return "I can only do that under niri."
    spotify = [w for w in windows if (w.get("app_id") or "").lower() == "spotify"]
    if not spotify:
        return "I can't find the Spotify window."
    focused = next((w["id"] for w in windows if w.get("is_focused")), None)

    def niri(*args: str) -> None:
        subprocess.run(["niri", "msg", "action", *args], env=env, capture_output=True,
                       timeout=5, check=False)

    niri("focus-window", "--id", str(spotify[0]["id"]))
    time.sleep(FOCUS_DELAY)  # give Spotify (X11) time to receive keyboard focus
    ok = _send_like_keys()
    time.sleep(0.04)
    if focused is not None and focused != spotify[0]["id"]:
        niri("focus-window", "--id", str(focused))
    return None if ok else "I couldn't press keys in Spotify. Check the JAB log for why."


# ydotool key codes: 56 = left Alt, 42 = left Shift, 48 = B
YDOTOOL_LIKE = ["key", "56:1", "42:1", "48:1", "48:0", "42:0", "56:0"]


def _ydotool_ready() -> bool:
    import os

    if not shutil.which("ydotool"):
        return False
    sock = os.environ.get("YDOTOOL_SOCKET") or f"/run/user/{os.getuid()}/.ydotool_socket"
    return os.path.exists(sock) or os.path.exists("/tmp/.ydotool_socket")


def _send_like_keys() -> bool:
    """Press Alt+Shift+B. ydotool acts as a real keyboard, so every app gets the keys,
    including X11 apps like Spotify. wtype (Wayland virtual keyboard) is the fallback, but
    XWayland apps often ignore its keys."""
    import sys

    tried = []
    if _ydotool_ready():
        r = subprocess.run(["ydotool", *YDOTOOL_LIKE], capture_output=True, text=True,
                           timeout=5, check=False)
        if r.returncode == 0:
            return True
        tried.append(f"ydotool: {r.stderr.strip() or r.returncode}")
    if shutil.which("wtype"):
        r = subprocess.run(["wtype", *LIKE_KEYS], capture_output=True, text=True, timeout=5,
                           check=False)
        if r.returncode == 0:
            return True
        tried.append(f"wtype: {r.stderr.strip() or r.returncode}")
    print(f"[jab] like shortcut failed: {'; '.join(tried) or 'no key tool'}", file=sys.stderr,
          flush=True)
    return False


def like_current(unlike: bool = False) -> str:
    player = pick_player()
    if not player:
        return "Nothing is playing right now."
    if "spotify" not in player.lower():
        return "I can only like songs in the Spotify app."
    track = current_track_id(player)
    liked = _liked()
    if not unlike and track and track in liked:
        return "You already liked this one."
    if unlike and track and track not in liked:
        return "I didn't like that one for you, so I'll leave it alone."
    problem = _press_like_in_spotify()
    if problem:
        return problem
    if track:
        _save_liked(liked - {track} if unlike else liked | {track})
    song = now_playing()
    if unlike:
        return f"Removed {song} from your liked songs." if song else "Removed from your likes."
    return f"Added {song} to your liked songs." if song else "Added to your liked songs."
