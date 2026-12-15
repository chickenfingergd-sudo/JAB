"""Configuration: defaults merged with ~/.config/jab/config.toml."""

from __future__ import annotations

import copy
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "jab"


def data_dir() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "jab"


DEFAULTS: dict[str, Any] = {
    "wake": {
        # Phrases Vosk listens for. Variants help when the model hears "jab" as a similar word.
        "phrases": ["hey jab"],
        # Double-check each wake with Whisper before answering. Fewer false wakes, ~0.5 s slower.
        "verify": True,
        "model_path": str(data_dir() / "models" / "vosk-model-small-en-us-0.15"),
    },
    "listen": {
        "sample_rate": 16000,
        "device": "",  # sounddevice input name or index; empty = system default (PipeWire)
        "silence_seconds": 0.9,  # stop recording after this much quiet once you start talking
        "max_seconds": 12.0,
        "no_speech_timeout": 5.0,  # give up if you say nothing after the wake word
        "min_rms": 350,  # lowest loudness that counts as speech (int16 RMS)
    },
    "stt": {
        "model": "base.en",  # faster-whisper size: tiny.en, base.en, small.en, ...
        "device": "cpu",
        "compute_type": "int8",
    },
    "tts": {
        "engine": "auto",  # auto | piper | espeak | none
        "piper_voice": str(data_dir() / "voices" / "en_US-lessac-medium.onnx"),
        "espeak_voice": "en-us",
        "espeak_speed": 170,
    },
    "llm": {
        "provider": "claude",  # claude | nvidia (free tier at build.nvidia.com) | openai
        "memory_turns": 8,  # past exchanges kept as context
        "memory_minutes": 5,  # forget the conversation after this long idle
    },
    "claude": {
        "model": "claude-opus-5-5",
        "effort": "low",  # low keeps spoken answers quick
        "max_tokens": 2048,
        "api_key": "",  # optional; ANTHROPIC_API_KEY or `ant auth login` also work
    },
    "nvidia": {
        "base_url": "https://integrate.api.nvidia.com/v1",
        "model": "auto",  # picks a live chat model; or set one, e.g. "meta/llama-3.3-70b-instruct"
        "max_tokens": 1024,
        "timeout_seconds": 20,
        "api_key_env": "NVIDIA_API_KEY",
        "api_key": "",
    },
    # Any other OpenAI-compatible server, e.g. a local Ollama: base_url = "http://localhost:11434/v1"
    "openai": {
        "base_url": "http://localhost:11434/v1",
        "model": "llama3.2",
        "max_tokens": 1024,
        "timeout_seconds": 60,
        "api_key_env": "OPENAI_API_KEY",
        "api_key": "local",
    },
    "apps": {
        "terminal": "",  # used for Terminal=true apps; empty = auto-detect
        # Spoken name -> app name or desktop file id.
        "aliases": {
            "browser": "brave",
            "web browser": "brave",
            "files": "file manager",
        },
    },
    "spotify": {
        "focus_delay": 0.12,  # seconds JAB waits on the Spotify window when liking a song
    },
    # Spoken phrase -> shell command, checked before anything else.
    "commands": {},
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


@dataclass
class Config:
    raw: dict[str, Any] = field(default_factory=lambda: copy.deepcopy(DEFAULTS))
    path: Path | None = None

    def __getitem__(self, section: str) -> dict[str, Any]:
        return self.raw[section]


def load_env_file(path: Path | None = None) -> None:
    """Read KEY=value lines from ~/.config/jab/env, so API keys work from any shell.

    Variables already set in the environment win.
    """
    p = path or config_dir() / "env"
    try:
        lines = p.read_text().splitlines()
    except OSError:
        return
    for line in lines:
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip().strip("'\"")
        if key and value and not os.environ.get(key):
            os.environ[key] = value


def load(path: str | Path | None = None) -> Config:
    load_env_file()
    p = Path(path).expanduser() if path else config_dir() / "config.toml"
    if p.exists():
        with open(p, "rb") as f:
            user = tomllib.load(f)
        return Config(_merge(DEFAULTS, user), p)
    return Config(copy.deepcopy(DEFAULTS), None)
