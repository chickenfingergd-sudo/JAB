import pytest

from jab import apps, config
from jab.commands import Router, clean

from .test_apps import make_apps


@pytest.fixture
def router(tmp_path):
    launched = []
    r = Router(config.load("/nonexistent.toml"), make_apps(tmp_path), launched.append)
    r.launched = launched
    return r


@pytest.mark.parametrize("raw,expected", [
    ("Hey JAB, open Brave.", "open Brave"),
    ("hey job open brave", "open brave"),
    ("Jab, can you open steam please?", "open steam"),
    ("What is the capital of France?", "What is the capital of France"),
])
def test_clean(raw, expected):
    assert clean(raw) == expected


@pytest.mark.parametrize("text", ["Hey JAB, open Brave.", "launch brave", "open the browser",
                                  "Could you open up Brave browser please"])
def test_open_brave(router, text):
    reply = router.handle(text)
    assert reply.handled
    assert reply.say == "Opening Brave Web Browser."
    assert router.launched[-1].id == "brave-browser.desktop"


def test_open_unknown_app(router):
    reply = router.handle("open discord")
    assert reply.handled and "couldn't find" in reply.say
    assert not router.launched


def test_start_unknown_goes_to_claude(router):
    assert not router.handle("start a ten minute timer").handled


def test_questions_go_to_claude(router):
    assert not router.handle("hey jab what's the tallest mountain on earth").handled


def test_time_and_quit(router):
    assert router.handle("what time is it").say.startswith("It's")
    assert router.handle("goodbye").quit
    assert router.handle("start over").reset_memory


def test_custom_command(router, monkeypatch):
    ran = []
    monkeypatch.setattr(apps, "spawn", lambda argv, cwd=None: ran.append(argv))
    router.cfg.raw["commands"] = {"lock the screen": "loginctl lock-session"}
    assert router.handle("Hey JAB, lock the screen.").say == "Done."
    assert ran == [["sh", "-c", "loginctl lock-session"]]


@pytest.mark.parametrize("text", ["What day is it today?", "what's the date today", "what is today"])
def test_date_questions_stay_local(router, text):
    assert router.handle(text).say.startswith("It's")


WINDOWS = [  # shaped like `niri msg --json windows` on Jaycob's machine
    {"id": 7, "app_id": "brave-browser", "title": "YouTube - Brave", "pid": 90739},
    {"id": 8, "app_id": "brave-browser", "title": "GitHub - Brave", "pid": 90739},
    {"id": 9, "app_id": "org.gnome.Nautilus", "title": "Home", "pid": 5},
    {"id": 10, "app_id": "vesktop", "title": "Discord", "pid": 6},
    {"id": 88, "app_id": "Spotify", "title": "Spotify Free", "pid": 1243},
    {"id": 91, "app_id": "Chromium-browser", "title": "Spotify - Web Player", "pid": 1243},
    {"id": 89, "app_id": "Alacritty", "title": "cava", "pid": 86754},
    {"id": 126, "app_id": "Alacritty", "title": "~: niri msg windows", "pid": 111901},
]


@pytest.fixture
def niri(monkeypatch):
    closed = []
    monkeypatch.setattr(apps, "niri_windows", lambda: WINDOWS)
    monkeypatch.setattr(apps, "close_windows", lambda ids: closed.extend(ids) or len(ids))
    return closed


@pytest.mark.parametrize("text", ["hey jab close brave", "Close the browser.", "quit brave",
                                  "close all brave windows"])
def test_close_app_closes_all_its_windows(router, niri, text):
    assert router.handle(text).say == "Closing Brave Web Browser."
    assert niri == [7, 8]


def test_close_files(router, niri):
    router.handle("close files")
    assert niri == [9]


def test_close_app_without_desktop_file(router, niri):
    assert router.handle("close vesktop").say == "Closing vesktop."
    assert niri == [10]


def test_close_app_not_running(router, niri, monkeypatch):
    import subprocess
    monkeypatch.setattr(apps.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 1))
    assert router.handle("close steam").say == "Steam isn't running."
    assert niri == []


def test_close_spotify_closes_its_chromium_window_too(router, niri):
    assert router.handle("close spotify").say == "Closing spotify."
    assert niri == [88, 91]


def test_close_terminal_program_by_title(router, niri):
    router.handle("close cava")
    assert niri == [89]
