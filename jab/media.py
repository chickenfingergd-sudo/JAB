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
