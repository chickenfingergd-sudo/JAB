"""Questions that aren't local commands go to Claude."""

from __future__ import annotations

import datetime as dt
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


class Brain:
    def __init__(self, cfg):
        import anthropic  # imported here so text-only tests don't need it

        c = cfg["claude"]
        self.model = c["model"]
        self.effort = c["effort"]
        self.max_tokens = int(c["max_tokens"])
        self.memory_turns = int(c["memory_turns"])
        self.memory_seconds = float(c["memory_minutes"]) * 60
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
        now = dt.datetime.now().strftime("%A %B %-d %Y, %-I:%M %p")
        messages = self.history + [
            {"role": "user", "content": f"[Local time: {now}]\n{question}"}
        ]

        buf = ""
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
                for text in stream.text_stream:
                    buf += text
                    parts = SENTENCE_END.split(buf)
                    for sentence in parts[:-1]:
                        if sentence.strip():
                            yield sentence.strip()
                    buf = parts[-1]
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

        if buf.strip():
            yield buf.strip()
        if final.stop_reason == "refusal":
            yield "Sorry, I can't help with that one."
            return
        # Append the full content (thinking blocks included) so history stays append-only.
        self.history = messages + [{"role": "assistant", "content": final.content}]
