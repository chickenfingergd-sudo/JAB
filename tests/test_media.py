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


@pytest.fixture
def liking(monkeypatch, tmp_path, ctl):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    pressed = []
    monkeypatch.setattr(media, "_press_like_in_spotify", lambda: pressed.append(1))
    monkeypatch.setattr(media, "current_track_id", lambda p: "/com/spotify/track/abc")
    return pressed


@pytest.mark.parametrize("text", ["I like this song", "add this song to my likes",
                                  "save this to my liked songs", "I love this track"])
def test_like(router, liking, text):
    assert router.handle(text).say == "Added Blinding Lights by The Weeknd to your liked songs."
    assert liking == [1]


def test_like_twice_does_not_unlike(router, liking):
    router.handle("I like this song")
    assert router.handle("like this song").say == "You already liked this one."
    assert liking == [1]
    assert router.handle("unlike this song").say.startswith("Removed")
    assert liking == [1, 1]


def test_like_needs_spotify(router, liking, ctl):
    ctl.players = {"brave.instance1": "Playing"}
    assert "Spotify app" in router.handle("I like this song").say
