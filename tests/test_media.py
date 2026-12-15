import subprocess

import pytest

from jab import config, media
from jab.commands import Router

from .test_apps import make_apps


class FakePlayerctl:
    def __init__(self, players):
        self.players = players  # name -> status
        self.calls = []

    def __call__(self, argv, **kw):
        args = argv[1:]
        self.calls.append(args)
        out = ""
        if args == ["-l"]:
            out = "\n".join(self.players)
        elif args[2:] == ["status"]:
            out = self.players[args[1]]
        elif "metadata" in args:
            out = "Blinding Lights|The Weeknd"
        return subprocess.CompletedProcess(argv, 0, out, "")


@pytest.fixture
def ctl(monkeypatch):
    fake = FakePlayerctl({"brave.instance123": "Paused", "spotify": "Playing"})
    monkeypatch.setattr(media.subprocess, "run", fake)
    monkeypatch.setattr(media, "available", lambda: True)
    return fake


@pytest.fixture
def router(tmp_path):
    return Router(config.load("/nonexistent.toml"), make_apps(tmp_path), lambda a: None)


@pytest.mark.parametrize("text,action", [
    ("Hey JAB, skip this song.", "next"), ("next song", "next"), ("skip", "next"),
    ("go to the next track", "next"),
    ("go to the previous song", "previous"), ("previous song", "previous"), ("go back", "previous"),
    ("play the last song", "previous"),
    ("pause the music", "pause"), ("pause", "pause"), ("stop the music", "pause"),
    ("resume", "play"), ("play the music", "play"), ("play", "play"),
])
def test_media_commands(router, ctl, text, action):
    reply = router.handle(text)
    assert reply.handled
    assert ["-p", "spotify", action] in ctl.calls


def test_prefers_the_playing_player(ctl):
    ctl.players = {"spotify": "Paused", "brave.instance1": "Playing"}
    assert media.pick_player() == "brave.instance1"


def test_now_playing(router, ctl):
    assert router.handle("what song is this").say == "This is Blinding Lights by The Weeknd."


def test_no_player(router, ctl):
    ctl.players = {}
    assert "don't see any music player" in router.handle("skip this song").say


def test_stop_alone_still_cancels(router, ctl):
    assert router.handle("stop").say == ""
    assert ctl.calls == []
