import numpy as np

from jab import config
from jab.listen import BLOCK_SECONDS, Recorder

N = int(16000 * BLOCK_SECONDS)


class FakeMic:
    def __init__(self, blocks):
        self.blocks = list(blocks)

    def read(self, timeout=1.0):
        return self.blocks.pop(0) if self.blocks else np.zeros(N, np.int16).tobytes()


def block(level):
    rng = np.random.default_rng(0)
    return (rng.standard_normal(N) * level).astype(np.int16).tobytes()


def test_records_speech_then_stops_on_silence():
    rec = Recorder(config.load("/nonexistent.toml"))
    blocks = [block(20)] * 5 + [block(3000)] * 10 + [block(20)] * 30
    audio = rec.record(FakeMic(blocks))
    # 3 blocks of lead-in + 10 speech + ~9 quiet blocks (0.9 s) before it stops
    assert audio is not None
    assert 20 <= len(audio) / N <= 24


def test_gives_up_without_speech(monkeypatch):
    rec = Recorder(config.load("/nonexistent.toml"))
    rec.no_speech = 0.0
    assert rec.record(FakeMic([block(20)] * 5)) is None


def test_confirms_wake():
    from jab.listen import confirms_wake

    for yes in ["Hey JAB.", "hey, jab open brave", "Hey Jeb, what time is it", "okay jab", "Next, hijab."]:
        assert confirms_wake(yes), yes
    for no in ["Hey Jack, did you finish?", "that was a good jab", "hey there", "the job is done",
               "Hey, did you get the job?"]:
        assert not confirms_wake(no), no
