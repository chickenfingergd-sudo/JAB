"""Microphone, wake word (Vosk, offline) and speech to text (faster-whisper, offline)."""

from __future__ import annotations

import json
import queue
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np

BLOCK_SECONDS = 0.1


class Microphone:
    """16 kHz mono int16 blocks from the default input (PipeWire via PortAudio)."""

    def __init__(self, sample_rate: int = 16000, device: str | int | None = None):
        import sounddevice as sd

        self.rate = sample_rate
        self.q: queue.Queue[bytes] = queue.Queue()
        if isinstance(device, str) and device.isdigit():
            device = int(device)
        self.stream = sd.RawInputStream(
            samplerate=sample_rate, blocksize=int(sample_rate * BLOCK_SECONDS),
            channels=1, dtype="int16", device=device or None, callback=self._callback)

    def _callback(self, data, frames, time_info, status):  # runs on the audio thread
        self.q.put(bytes(data))

    def __enter__(self):
        self.stream.start()
        return self

    def __exit__(self, *exc):
        self.stream.stop()
        self.stream.close()

    def read(self, timeout: float = 1.0) -> bytes | None:
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return None

    def flush(self) -> None:
        """Drop audio captured while JAB was talking, so it doesn't hear itself."""
        while not self.q.empty():
            self.q.get_nowait()


def rms(block: bytes) -> float:
    a = np.frombuffer(block, dtype=np.int16).astype(np.float32)
    return float(np.sqrt(np.mean(a * a))) if a.size else 0.0


class WakeWord:
    def __init__(self, model_path: str, phrases: list[str], sample_rate: int = 16000):
        import vosk

        vosk.SetLogLevel(-1)
        path = Path(model_path).expanduser()
        if not path.exists():
            sys.exit(f"[jab] Vosk model not found at {path}. Run ./install.sh first.")
        self.model = vosk.Model(str(path))
        self.phrases = [p.lower() for p in phrases]
        self.rate = sample_rate
        self._new()

    def _new(self) -> None:
        import vosk

        grammar = json.dumps(self.phrases + ["[unk]"])
        self.rec = vosk.KaldiRecognizer(self.model, self.rate, grammar)

    def _hit(self, text: str) -> bool:
        return any(p in text for p in self.phrases)

    def heard(self, block: bytes) -> bool:
        if self.rec.AcceptWaveform(block):
            return self._hit(json.loads(self.rec.Result()).get("text", ""))
        partial = json.loads(self.rec.PartialResult()).get("partial", "")
        if self._hit(partial):
            self._new()  # reset so the same words don't fire twice
            return True
        return False

    def reset(self) -> None:
        self._new()


class Recorder:
    """Record one utterance: wait for speech, stop after a stretch of silence."""

    def __init__(self, cfg):
        c = cfg["listen"]
        self.silence = float(c["silence_seconds"])
        self.max_seconds = float(c["max_seconds"])
        self.no_speech = float(c["no_speech_timeout"])
        self.min_rms = float(c["min_rms"])
        self.noise_floor = self.min_rms / 3

    def observe_idle(self, block: bytes) -> None:
        """Track room noise while waiting for the wake word."""
        self.noise_floor = 0.95 * self.noise_floor + 0.05 * rms(block)

    def record(self, mic: Microphone) -> np.ndarray | None:
        threshold = max(self.min_rms, self.noise_floor * 3)
        before: deque[bytes] = deque(maxlen=3)  # a little audio from just before speech
        frames: list[bytes] = []
        quiet = 0.0
        start = time.monotonic()
        while time.monotonic() - start < self.max_seconds:
            block = mic.read()
            if block is None:
                continue
            loud = rms(block) > threshold
            if not frames:
                if loud:
                    frames = [*before, block]
                else:
                    before.append(block)
                    if time.monotonic() - start > self.no_speech:
                        return None
                continue
            frames.append(block)
            quiet = 0.0 if loud else quiet + BLOCK_SECONDS
            if quiet >= self.silence:
                break
        if not frames:
            return None
        return np.frombuffer(b"".join(frames), dtype=np.int16).astype(np.float32) / 32768.0


class Transcriber:
    def __init__(self, cfg):
        from faster_whisper import WhisperModel

        s = cfg["stt"]
        self.model = WhisperModel(s["model"], device=s["device"], compute_type=s["compute_type"])

    def transcribe(self, audio: np.ndarray) -> str:
        segments, _ = self.model.transcribe(
            audio, language="en", beam_size=1, condition_on_previous_text=False,
            initial_prompt="Hey JAB, open Brave.")
        return " ".join(s.text.strip() for s in segments).strip()
