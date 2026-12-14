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


def test_nvidia_brain_streams_and_remembers(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    cfg = nvidia_cfg()
    cfg.raw["nvidia"]["model"] = "meta/llama-3.3-70b-instruct"
    b = brain.make_brain(cfg)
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


def test_rank_models_prefers_chat_models():
    ids = ["nvidia/nv-embedqa-e5-v5", "meta/llama-guard-4-12b", "deepseek-ai/deepseek-r1",
           "meta/llama-3.3-70b-instruct", "qwen/qwen2.5-coder-32b-instruct", "google/gemma-3-27b-it"]
    ranked = brain.rank_models(ids)
    assert ranked[0] == "meta/llama-3.3-70b-instruct"
    assert "nvidia/nv-embedqa-e5-v5" not in ranked
    assert "meta/llama-guard-4-12b" not in ranked
    assert "qwen/qwen2.5-coder-32b-instruct" not in ranked


def test_retired_model_falls_back(tmp_path, monkeypatch):
    try:
        import httpx2 as httpx  # openai 3.x
    except ImportError:
        import httpx
    import openai

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    cfg = nvidia_cfg()
    cfg.raw["nvidia"]["model"] = "meta/llama-3.3-70b-instruct"
    b = brain.make_brain(cfg)

    class Completions(FakeCompletions):
        def create(self, **kw):
            self.calls.append(kw)
            if kw["model"] == "meta/llama-3.3-70b-instruct":
                req = httpx.Request("POST", "https://x/v1/chat/completions")
                raise openai.APIStatusError("Gone", response=httpx.Response(410, request=req),
                                            body=None)
            return fake_stream(["Paris."])

    fake = Completions()
    models = SimpleNamespace(list=lambda: [SimpleNamespace(id=i) for i in
                                           ["meta/llama-3.3-70b-instruct", "nvidia/nv-embed-v1",
                                            "qwen/qwen3-235b-a22b"]])
    b.client = SimpleNamespace(chat=SimpleNamespace(completions=fake), models=models)
    assert list(b.ask("capital of France?")) == ["Paris."]
    assert b.model == "qwen/qwen3-235b-a22b"
    assert (tmp_path / "jab" / "nvidia-model").read_text() == "qwen/qwen3-235b-a22b"


def test_benchmark_picks_fastest(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    b = brain.make_brain(nvidia_cfg())
    t = {"now": 0.0}
    monkeypatch.setattr(brain.time, "monotonic", lambda: t["now"])
    delays = {"meta/llama-3.3-70b-instruct": 5.0, "google/gemma-3-27b-it": 1.0}

    class Stream:
        def __init__(self, model):
            self.model = model

        def __iter__(self):
            t["now"] += delays[self.model]
            yield from fake_stream(["Hi."])

        def close(self):
            pass

    comp = SimpleNamespace(create=lambda **kw: Stream(kw["model"]))
    models = SimpleNamespace(list=lambda: [SimpleNamespace(id=i) for i in delays])
    b.client = SimpleNamespace(chat=SimpleNamespace(completions=comp), models=models)
    b.benchmark()
    assert b.model == "google/gemma-3-27b-it"
    assert (tmp_path / "jab" / "nvidia-model").read_text() == "google/gemma-3-27b-it"
