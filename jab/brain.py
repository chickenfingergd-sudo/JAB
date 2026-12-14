"""Questions that aren't local commands go to an AI model: Claude, or NVIDIA's free API."""

from __future__ import annotations

import datetime as dt
import os
import re
import time
from pathlib import Path
from typing import Iterator

SYSTEM_PROMPT = """You are JAB, a voice assistant running on the user's Linux desktop \
(CachyOS with the niri Wayland compositor). Everything you write is read aloud by a \
text-to-speech engine, so:
- Answer in plain spoken sentences. No markdown, bullet points, headings, tables, code \
blocks, URLs or emoji.
- Keep it short: one to three sentences unless the user asks for detail or a step by step.
- Write numbers, units and symbols the way a person would say them.
- If you are unsure or the question needs live information you don't have, say so briefly.
Local commands such as opening apps are handled before questions reach you, so if the user \
asks you to do something on the computer that you can't do, tell them in one sentence."""

SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def sentences(chunks: Iterator[str]) -> Iterator[str]:
    """Regroup streamed text into whole sentences so speech can start early."""
    buf = ""
    for text in chunks:
        buf += text
        parts = SENTENCE_END.split(buf)
        for sentence in parts[:-1]:
            if sentence.strip():
                yield sentence.strip()
        buf = parts[-1]
    if buf.strip():
        yield buf.strip()


def local_time() -> str:
    return dt.datetime.now().strftime("%A %B %-d %Y, %-I:%M %p")


def make_brain(cfg):
    provider = cfg["llm"]["provider"].lower()
    if provider == "claude":
        return ClaudeBrain(cfg)
    if provider in ("nvidia", "openai"):
        return OpenAICompatibleBrain(cfg, provider)
    raise ValueError(f"unknown [llm] provider {provider!r}: use claude, nvidia or openai")


class ClaudeBrain:
    def __init__(self, cfg):
        import anthropic  # imported here so text-only tests don't need it

        c = cfg["claude"]
        self.model = c["model"]
        self.effort = c["effort"]
        self.max_tokens = int(c["max_tokens"])
        self.memory_turns = int(cfg["llm"]["memory_turns"])
        self.memory_seconds = float(cfg["llm"]["memory_minutes"]) * 60
        self.client = anthropic.Anthropic(api_key=c["api_key"]) if c.get("api_key") \
            else anthropic.Anthropic()
        self.history: list[dict] = []
        self.last_used = 0.0

    def reset(self) -> None:
        self.history = []

    def ask(self, question: str) -> Iterator[str]:
        """Stream Claude's answer, yielding whole sentences as they are ready."""
        import anthropic

        if time.monotonic() - self.last_used > self.memory_seconds:
            self.history = []
        self.last_used = time.monotonic()
        # Keep whole exchanges only (user, assistant pairs) so the history stays valid.
        self.history = self.history[-2 * self.memory_turns:]
        messages = self.history + [
            {"role": "user", "content": f"[Local time: {local_time()}]\n{question}"}
        ]

        try:
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=self.max_tokens,
                system=SYSTEM_PROMPT,
                messages=messages,
                output_config={"effort": self.effort},
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            ) as stream:
                yield from sentences(stream.text_stream)
                final = stream.get_final_message()
        except anthropic.AuthenticationError:
            yield "I can't reach Claude because my API key is wrong."
            return
        except TypeError as e:  # the SDK found no credentials at all
            if "authentication" not in str(e):
                raise
            yield "I can't reach Claude yet. Add your Anthropic API key to the jab env file."
            return
        except anthropic.RateLimitError:
            yield "Claude is rate limiting me right now. Try again in a minute."
            return
        except anthropic.APIStatusError as e:
            yield f"Claude returned an error, status {e.status_code}."
            return
        except anthropic.APIConnectionError:
            yield "I can't reach Claude. Check your internet connection."
            return

        if final.stop_reason == "refusal":
            yield "Sorry, I can't help with that one."
            return
        # Append the full content (thinking blocks included) so history stays append-only.
        self.history = messages + [{"role": "assistant", "content": final.content}]


class OpenAICompatibleBrain:
    """Any OpenAI-style chat API. Preset for NVIDIA's free API at build.nvidia.com."""

    def __init__(self, cfg, provider: str):
        import openai

        c = cfg[provider]
        self.name = "NVIDIA" if provider == "nvidia" else "the AI service"
        self.model = c["model"]
        self.max_tokens = int(c["max_tokens"])
        self.memory_turns = int(cfg["llm"]["memory_turns"])
        self.memory_seconds = float(cfg["llm"]["memory_minutes"]) * 60
        key = c.get("api_key") or os.environ.get(c["api_key_env"], "")
        # Free endpoints can queue a request for minutes. Don't wait that long: in auto mode a
        # model that doesn't start answering in time is skipped for a faster one.
        self.timeout = float(c.get("timeout_seconds", 20))
        self.client = openai.OpenAI(base_url=c["base_url"], api_key=key or "missing",
                                    timeout=openai.Timeout(self.timeout, connect=10.0),
                                    max_retries=0)
        self.auto = c["model"] == "auto"
        self.has_key = bool(key)
        self.key_env = c["api_key_env"]
        self.history: list[dict] = []
        self.last_used = 0.0
        self.provider = provider
        self.dead: set[str] = set()
        self.cache = cache_file(provider)
        if self.model == "auto" and self.cache.exists():
            self.model = self.cache.read_text().strip() or "auto"

    def reset(self) -> None:
        self.history = []

    def available_models(self) -> list[str]:
        """Chat models the server lists, best first for a voice assistant."""
        ids = [m.id for m in self.client.models.list()]
        return rank_models(ids)

    def _next_model(self) -> str | None:
        for m in self.available_models():
            if m not in self.dead:
                return m
        return None

    def benchmark(self, count: int = 8) -> list[tuple[str, float | None]]:
        """Time how fast each likely model starts answering. Saves the fastest for auto mode."""
        import openai

        prompt = [{"role": "system", "content": SYSTEM_PROMPT},
                  {"role": "user", "content": "In one short sentence, why is the sky blue?"}]
        results: list[tuple[str, float | None]] = []
        for model in self.available_models()[:count]:
            start = time.monotonic()
            first = None
            try:
                stream = self.client.chat.completions.create(
                    model=model, messages=prompt, max_tokens=60, stream=True)
                for event in stream:
                    if event.choices and event.choices[0].delta.content:
                        first = time.monotonic() - start
                        break
                stream.close()
            except (openai.APIError, openai.OpenAIError):
                first = None
            print(f"  {model:55} {f'{first:5.1f}s' if first is not None else 'failed'}",
                  flush=True)
            results.append((model, first))
        working = sorted((t, m) for m, t in results if t is not None)
        if working:
            self.model = working[0][1]
            self.cache.parent.mkdir(parents=True, exist_ok=True)
            self.cache.write_text(self.model)
        return results

    def _open(self, messages: list[dict]):
        """Start a streamed reply, moving to another model if this one is retired."""
        import openai

        for _ in range(6):
            if self.model == "auto":
                self.model = self._next_model() or ""
                if not self.model:
                    raise LookupError("no chat models available")
            try:
                stream = self.client.chat.completions.create(
                    model=self.model, messages=messages, max_tokens=self.max_tokens,
                    temperature=0.5, stream=True)
                if self.model not in getattr(self, "_announced", set()):
                    print(f"[jab] using model {self.model}", flush=True)
                    self._announced = {self.model}
                    self.cache.parent.mkdir(parents=True, exist_ok=True)
                    self.cache.write_text(self.model)
                return stream
            except openai.APIStatusError as e:
                # 404: unknown model, 410: retired, 400/422 often: model can't chat
                if e.status_code not in (400, 404, 410, 422):
                    raise
                print(f"[jab] model {self.model} failed ({e.status_code}), trying another",
                      flush=True)
            except openai.APITimeoutError:
                if not self.auto:
                    raise
                print(f"[jab] model {self.model} took over {self.timeout:.0f}s, trying another",
                      flush=True)
            self.dead.add(self.model)
            self.model = "auto"
            if self.cache.exists():
                self.cache.unlink()
        raise LookupError("no working chat model found")

    def ask(self, question: str) -> Iterator[str]:
        import openai

        if not self.has_key:
            yield f"I can't reach {self.name} yet. Add {self.key_env} to the jab env file."
            return
        if time.monotonic() - self.last_used > self.memory_seconds:
            self.history = []
        self.last_used = time.monotonic()
        self.history = self.history[-2 * self.memory_turns:]
        user = {"role": "user", "content": f"[Local time: {local_time()}]\n{question}"}
        messages = [{"role": "system", "content": SYSTEM_PROMPT}, *self.history, user]

        answer: list[str] = []

        def chunks() -> Iterator[str]:
            stream = self._open(messages)
            for event in stream:
                if event.choices and event.choices[0].delta.content:
                    answer.append(event.choices[0].delta.content)
                    yield event.choices[0].delta.content

        try:
            yield from sentences(_strip_think(chunks()))
        except (openai.AuthenticationError, openai.PermissionDeniedError):
            yield (f"{self.name} rejected my API key. Check the key, and that your account "
                   "has access to the public API endpoints.")
            return
        except LookupError:
            yield f"I couldn't find a working chat model on {self.name}. Run jab --models."
            return
        except openai.RateLimitError:
            yield f"{self.name} is rate limiting me right now. Try again in a minute."
            return
        except openai.APIStatusError as e:
            yield f"{self.name} returned an error, status {e.status_code}."
            return
        except openai.APITimeoutError:
            yield f"{self.name} is taking too long to answer. Try again in a moment."
            return
        except openai.APIConnectionError:
            yield f"I can't reach {self.name}. Check your internet connection."
            return
        self.history += [user, {"role": "assistant", "content": "".join(answer)}]


def cache_file(provider: str) -> Path:
    from jab.config import data_dir

    return data_dir() / f"{provider}-model"


# Free NVIDIA models come and go (a retired one answers 410), so "auto" picks one from what is
# listed right now. Earlier patterns are preferred: big general chat models that answer fast.
# Mid-sized models first: huge ones (hundreds of billions of parameters) are slow on the free tier.
PREFERRED = ["llama-3.3-70b", "llama-4-maverick", "llama-4-scout", "llama-4", "mistral-small",
             "mistral-medium", "gpt-oss-120b", "gpt-oss", "qwen3-next", "qwen3", "gemma-3",
             "nemotron", "llama", "mistral", "qwen", "gemma", "kimi", "glm", "deepseek"]
NOT_CHAT = ["embed", "rerank", "guard", "safety", "reward", "parse", "ocr", "clip", "vision",
            "-vl", "vila", "deplot", "kosmos", "fuyu", "paligemma", "neva", "coder", "code",
            "retriever", "nv-embed", "asr", "tts", "translate", "riva", "detector", "pii",
            "content-safety", "topic-control", "jailbreak", "math", "base"]


def rank_models(ids: list[str]) -> list[str]:
    chat = [i for i in ids if not any(bad in i.lower() for bad in NOT_CHAT)]

    def key(i: str):
        low = i.lower()
        pos = next((n for n, p in enumerate(PREFERRED) if p in low), len(PREFERRED))
        return (pos, "instruct" not in low and "chat" not in low, i)

    return sorted(chat, key=key)


def _strip_think(chunks: Iterator[str]) -> Iterator[str]:
    """Some free models (DeepSeek R1, Qwen) stream <think>...</think> first. Don't read it aloud."""
    buf = ""
    thinking = None  # None = not decided yet
    for text in chunks:
        if thinking is False:
            yield text
            continue
        buf += text
        if thinking is None:
            stripped = buf.lstrip()
            if len(stripped) < 7 and "<think>".startswith(stripped):
                continue  # might still be the start of <think>
            thinking = stripped.startswith("<think>")
            if not thinking:
                yield buf
                buf = ""
                continue
        if "</think>" in buf:
            thinking = False
            rest = buf.split("</think>", 1)[1]
            buf = ""
            if rest:
                yield rest
    if thinking is None and buf:
        yield buf
