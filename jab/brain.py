"""Questions that aren't local commands go to an AI model: Claude, or NVIDIA's free API."""

from __future__ import annotations

import datetime as dt
import os
import re
import time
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
        self.client = openai.OpenAI(base_url=c["base_url"], api_key=key or "missing")
        self.has_key = bool(key)
        self.key_env = c["api_key_env"]
        self.history: list[dict] = []
        self.last_used = 0.0

    def reset(self) -> None:
        self.history = []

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
            stream = self.client.chat.completions.create(
                model=self.model, messages=messages, max_tokens=self.max_tokens,
                temperature=0.5, stream=True)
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
        except openai.NotFoundError:
            yield f"{self.name} doesn't know the model {self.model}. Check the model name."
            return
        except openai.RateLimitError:
            yield f"{self.name} is rate limiting me right now. Try again in a minute."
            return
        except openai.APIStatusError as e:
            yield f"{self.name} returned an error, status {e.status_code}."
            return
        except openai.APIConnectionError:
            yield f"I can't reach {self.name}. Check your internet connection."
            return
        self.history += [user, {"role": "assistant", "content": "".join(answer)}]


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
