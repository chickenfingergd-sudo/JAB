from types import SimpleNamespace

import pytest

from jab import brain, config


def test_sentences_regroups_stream():
    chunks = ["Mount Ever", "est is the tall", "est. It is 8,849 m", "eters high! Neat"]
    assert list(brain.sentences(iter(chunks))) == [
        "Mount Everest is the tallest.", "It is 8,849 meters high!", "Neat"]


@pytest.mark.parametrize("chunks,expected", [
    (["<thi", "nk>hmm, ", "let me think</th", "ink>\n\nHello there."], "\n\nHello there."),
    (["Hello", " there."], "Hello there."),
    (["<b>bold</b>"], "<b>bold</b>"),
    (["  <think>x</think>Hi"], "Hi"),
])
def test_strip_think(chunks, expected):
    assert "".join(brain._strip_think(iter(chunks))) == expected


def fake_stream(texts):
    for t in texts:
        yield SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=t))])


class FakeCompletions:
    def __init__(self):
        self.calls = []

    def create(self, **kw):
        self.calls.append(kw)
        return fake_stream(["Paris is the capital. ", "Anything else?"])


def nvidia_cfg():
    cfg = config.load("/nonexistent.toml")
    cfg.raw["llm"]["provider"] = "nvidia"
    cfg.raw["nvidia"]["api_key"] = "nvapi-test"
    return cfg


def test_nvidia_brain_streams_and_remembers():
    b = brain.make_brain(nvidia_cfg())
    assert isinstance(b, brain.OpenAICompatibleBrain)
    assert str(b.client.base_url).startswith("https://integrate.api.nvidia.com/v1")
    fake = FakeCompletions()
    b.client = SimpleNamespace(chat=SimpleNamespace(completions=fake))

    assert list(b.ask("capital of France?")) == ["Paris is the capital.", "Anything else?"]
    list(b.ask("and Spain?"))
    msgs = fake.calls[1]["messages"]
    assert fake.calls[1]["model"] == "meta/llama-3.3-70b-instruct"
    assert [m["role"] for m in msgs] == ["system", "user", "assistant", "user"]
    assert msgs[2]["content"] == "Paris is the capital. Anything else?"


def test_nvidia_without_key(monkeypatch):
    monkeypatch.delenv("NVIDIA_API_KEY", raising=False)
    cfg = nvidia_cfg()
    cfg.raw["nvidia"]["api_key"] = ""
    assert "NVIDIA_API_KEY" in next(brain.make_brain(cfg).ask("hi"))


def test_unknown_provider():
    cfg = config.load("/nonexistent.toml")
    cfg.raw["llm"]["provider"] = "nope"
    with pytest.raises(ValueError):
        brain.make_brain(cfg)
