"""Local commands. Anything not handled here goes to Claude."""

from __future__ import annotations

import datetime as dt
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable

from jab import apps as appmod
from jab import media

WAKE_PREFIX = re.compile(r"^\s*(hey|hay|hi|okay|ok|a)?[\s,]*(jab|jabb|job|jeb|jap|jav)\b[\s,.!?]*",
                         re.IGNORECASE)
POLITE = re.compile(r"^(please|can you|could you|would you|will you|go ahead and)\s+", re.I)


@dataclass
class Reply:
    say: str = ""
    handled: bool = True
    quit: bool = False
    reset_memory: bool = False


def clean(text: str) -> str:
    """Normalise a transcript: drop the wake word, filler and end punctuation."""
    t = WAKE_PREFIX.sub("", text.strip())
    t = t.strip().rstrip(".!?").strip()
    for _ in range(2):
        t = POLITE.sub("", t)
    t = re.sub(r"\s+please$", "", t, flags=re.I)
    return t.strip(" ,")


def _run(argv: list[str]) -> bool:
    if not shutil.which(argv[0]):
        return False
    return subprocess.run(argv, check=False, capture_output=True, timeout=5).returncode == 0


# Spoken words for symbols, for commands like "ls dash la".
SPOKEN_SYMBOLS = [(r"\bdash dash\b ?", "--"), (r"\b(dash|minus|hyphen)\b ?", "-"),
                  (r" ?\bdot\b ?", "."), (r" ?\bslash\b ?", "/"), (r"\btilde\b", "~"),
                  (r" ?\bpipe\b ?", " | ")]

# Never run these from a voice command: one misheard word could cost you files.
DANGEROUS = {"rm", "rmdir", "dd", "mkfs", "shred", "wipefs", "fdisk", "parted", "sudo", "doas",
             "su", "chmod", "chown", "mv", "kill", "killall", "pkill", "shutdown", "reboot",
             "poweroff", "halt", "truncate", "format", "systemctl", "pacman", "paru", "yay"}

TERMINAL_PATTERNS = [
    r"(open|launch|start|bring up|pull up) (up )?(a |the |my )?(new )?terminal,? (and|then|to)? ?"
    r"(run|type|execute|start|launch|open|do)\s+(?P<cmd>.+)",
    r"(run|execute|start|launch|open) (?P<cmd>.+?) in (a|the|my) (new )?terminal",
    r"in (a|the|my) (new )?terminal,? (run|type|execute|start|launch|open)\s+(?P<cmd>.+)",
    r"(run|execute) (the )?command (?P<cmd>.+)",
]


def spoken_to_command(spoken: str) -> str:
    cmd = spoken.strip().strip("\"'`").rstrip(".!?").lower()
    cmd = re.sub(r"^(the )?(command|program) ", "", cmd)
    for pattern, symbol in SPOKEN_SYMBOLS:
        cmd = re.sub(pattern, symbol, cmd)
    return re.sub(r"\s+", " ", cmd).strip()


def fix_program_name(cmd: str) -> str | None:
    """Make sure the program exists. Whisper may hear "cava" as "kava", so pick the closest
    installed program when the heard one doesn't exist."""
    import difflib
    import os

    words = cmd.split()
    if not words:
        return None
    if shutil.which(words[0]):
        return cmd
    programs = set()
    for d in os.environ.get("PATH", "").split(":"):
        try:
            programs.update(os.listdir(d))
        except OSError:
            continue
    close = difflib.get_close_matches(words[0], programs, n=1, cutoff=0.75)
    if not close:
        return None
    return " ".join([close[0], *words[1:]])


class Router:
    def __init__(self, cfg, app_list: list[appmod.DesktopApp] | None = None,
                 launcher: Callable[[appmod.DesktopApp], None] | None = None):
        self.cfg = cfg
        self._apps = app_list
        self._launch = launcher or (lambda a: appmod.launch(a, cfg["apps"].get("terminal", "")))

    @property
    def apps(self) -> list[appmod.DesktopApp]:
        if self._apps is None:
            self._apps = appmod.load_apps()
        return self._apps

    def refresh_apps(self) -> None:
        self._apps = None

    def find(self, name: str) -> appmod.DesktopApp | None:
        app = appmod.find_app(name, self.apps, self.cfg["apps"].get("aliases", {}))
        if app is None:  # maybe it was installed since we started
            self.refresh_apps()
            app = appmod.find_app(name, self.apps, self.cfg["apps"].get("aliases", {}))
        return app

    def handle(self, text: str) -> Reply:
        t = clean(text)
        low = t.lower()
        if not low:
            return Reply("Yes?")

        for phrase, shell in self.cfg["commands"].items():
            if low == phrase.lower().strip():
                appmod.spawn(["sh", "-c", shell])
                return Reply("Done.")

        if re.fullmatch(r"(stop|cancel|never ?mind|nothing|forget it|shut up|be quiet)", low):
            return Reply("")
        if re.fullmatch(r"(goodbye|bye|exit|quit|shut down|turn off)( jab)?", low):
            return Reply("Goodbye.", quit=True)
        if re.fullmatch(r"(new conversation|start over|forget (that|everything|the conversation)"
                        r"|clear (the )?(conversation|memory))", low):
            return Reply("Okay, starting fresh.", reset_memory=True)

        for pattern in TERMINAL_PATTERNS:
            m = re.fullmatch(pattern, low)
            if m:
                return self._terminal(m.group("cmd"))
        if re.fullmatch(r"(open|launch|start|bring up|pull up) (up )?(a |the |my )?(new )?terminal"
                        r"( window)?", low):
            term = appmod.open_terminal(self.cfg["apps"].get("terminal", ""))
            return Reply("Opening a terminal." if term else "I couldn't find a terminal app.")

        m = re.fullmatch(r"(open|launch|start|run|load|fire up|bring up)\s+(up\s+)?(the\s+|my\s+)?(.+?)"
                         r"(\s+(app|application|program))?", low)
        if m:
            definite = m.group(1) in ("open", "launch")
            return self._open(m.group(4), definite)

        if re.fullmatch(r"close (this|the|that)?\s*window|close it", low):
            if _run(["niri", "msg", "action", "close-window"]):
                return Reply("Closed.")
            return Reply("I can only close windows under niri.")
        m = re.fullmatch(r"(close|quit|kill|exit|shut)\s+(down\s+)?(all\s+)?(the\s+|my\s+)?(.+?)"
                         r"(\s+(app|application|program|windows?))?", low)
        if m:
            name = m.group(5)
            app = self.find(name)
            if app:
                return Reply(f"Closing {app.name}." if appmod.close(app)
                             else f"{app.name} isn't running.")
            windows = appmod.niri_windows()
            ids = appmod.window_ids_named(name, windows) if windows else []
            if ids and appmod.close_windows(ids):
                return Reply(f"Closing {name}.")
            return Reply(handled=False)

        reply = self._media(low)
        if reply:
            return reply

        m = re.fullmatch(r"(turn |set )?(the )?volume (up|down)|(louder|quieter)", low)
        if m:
            up = (m.group(3) == "up") or (m.group(4) == "louder")
            ok = _run(["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@",
                       "10%+" if up else "10%-"])
            return Reply("" if ok else "I couldn't change the volume. Is wireplumber running?")
        if re.fullmatch(r"(mute|unmute)( (the )?(sound|volume|audio))?", low):
            ok = _run(["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "toggle"])
            return Reply("" if ok else "I couldn't change the volume.")

        if re.fullmatch(r"what('s| is) the time( right now| now)?|what time is it( right now| now)?|time", low):
            now = dt.datetime.now()
            return Reply(f"It's {now.strftime('%-I:%M %p')}.")
        if re.fullmatch(r"what('s| is) (the date|today('s date)?)( today)?|what day is (it|today)( today)?"
                        r"|what('s| is) today|what day of the week is it( today)?", low):
            return Reply(f"It's {dt.date.today().strftime('%A, %B %-d')}.")

        return Reply(handled=False)

    MEDIA = [
        ("next", r"(skip|next)( (this|the|that))?( (song|track|one|video))?( please)?"
                 r"|(play |go to )?(the )?next (song|track|video|one)|skip (ahead|it)"),
        ("previous", r"(go )?(back|previous)( (a|one))?( (song|track|video))?"
                     r"|(play |go to |go back to )?(the )?(previous|last) (song|track|video|one)"
                     r"|replay (the )?(previous|last) (song|track)"),
        ("pause", r"(pause|stop)( (the|this|my))?( (music|song|track|video|spotify|playback))?"),
        ("play", r"(play|resume|unpause|continue)( (the|my))?( (music|song|track|video|spotify|"
                 r"playback))?|keep playing"),
        ("like", r"(i )?(really )?(like|love) (this|that|the) (song|track)|like (this|it)"
                 r"|(add|save|put) (this|that|the|it)( (song|track))? (to|in) (my )?"
                 r"(likes|liked songs|liked|favorites|favourites)|(like|heart) (this|the current) "
                 r"(song|track)"),
        ("unlike", r"(i )?(don't|do not) like (this|that|the) (song|track)|unlike (this|that|it)"
                   r"( (song|track))?|remove (this|that|it)( (song|track))? from (my )?"
                   r"(likes|liked songs|favorites|favourites)"),
        ("now", r"what('s| is) (this|the|that) (song|track)( called)?|what('s| is) playing"
                r"|what song is (this|playing)|who (sings|is singing) (this|that)( song)?"),
    ]

    def _media(self, low: str) -> Reply | None:
        for action, pattern in self.MEDIA:
            if not re.fullmatch(pattern, low):
                continue
            if not media.available():
                return Reply("I need playerctl for that. Install it with pacman.")
            if action in ("like", "unlike"):
                media.FOCUS_DELAY = float(self.cfg["spotify"]["focus_delay"])
                return Reply(media.like_current(unlike=action == "unlike"))
            if action == "now":
                song = media.now_playing()
                return Reply(f"This is {song}." if song else "Nothing is playing right now.")
            if media.control(action) is None:
                return Reply("I don't see any music player running.")
            return Reply("")  # the music changing is answer enough
        return None

    def _terminal(self, spoken: str) -> Reply:
        cmd = spoken_to_command(spoken)
        if not cmd:
            return Reply("What should I run?")
        if cmd.split()[0] in DANGEROUS or re.search(r"[;&|>]\s*(" + "|".join(DANGEROUS) + r")\b",
                                                    cmd):
            return Reply(f"I won't run {cmd.split()[0]} from a voice command. Type that one "
                         "yourself.")
        fixed = fix_program_name(cmd)
        if not fixed:
            return Reply(f"I couldn't find a program called {cmd.split()[0]}.")
        if fixed.split()[0] in DANGEROUS:
            return Reply("I won't run that from a voice command.")
        term = appmod.open_terminal(self.cfg["apps"].get("terminal", ""), fixed)
        if not term:
            return Reply("I couldn't find a terminal app.")
        return Reply(f"Running {fixed}.")

    def _open(self, name: str, definite: bool = True) -> Reply:
        name = re.sub(r"^(the|my)\s+", "", name.strip())
        app = self.find(name)
        if not app:
            # "start a timer" is probably a question for Claude, "open foo" is not
            return Reply(f"I couldn't find an app called {name}.") if definite else Reply(handled=False)
        try:
            self._launch(app)
        except (OSError, ValueError, subprocess.SubprocessError) as e:
            return Reply(f"I couldn't open {app.name}: {e}")
        return Reply(f"Opening {app.name}.")
