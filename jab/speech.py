"""Text to speech: Piper (natural, offline) with espeak-ng as a fallback."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path


class Speaker:
    def __init__(self, cfg):
        t = cfg["tts"]
        self.engine = t["engine"]
        self.espeak_voice = t["espeak_voice"]
        self.espeak_speed = str(t["espeak_speed"])
        self.voice = None
        if self.engine in ("auto", "piper"):
            self.voice = self._load_piper(Path(t["piper_voice"]).expanduser())
            if self.voice is None and self.engine == "piper":
                print("[jab] Piper voice not found, falling back to espeak-ng", file=sys.stderr)
        if self.voice is not None:
            self.engine = "piper"
        elif self.engine != "none":
            self.engine = "espeak" if shutil.which("espeak-ng") else "none"

    @staticmethod
    def _load_piper(path: Path):
        if not path.exists():
            return None
        try:
            from piper_tts import PiperVoice
        except ImportError:
            try:
                from piper import PiperVoice  # older package name
            except ImportError:
                return None
        return PiperVoice.load(str(path))

    def say(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        print(f"JAB: {text}", flush=True)
        if self.engine == "piper":
            import numpy as np
            import sounddevice as sd

            chunks = list(self.voice.synthesize(text))
            if not chunks:
                return
            audio = np.concatenate([c.audio_int16_array for c in chunks])
            sd.play(audio, chunks[0].sample_rate)
            sd.wait()
        elif self.engine == "espeak":
            subprocess.run(["espeak-ng", "-v", self.espeak_voice, "-s", self.espeak_speed, text],
                           check=False)


def chime(rising: bool = True) -> None:
    """Short two-note beep so you know JAB heard the wake word."""
    try:
        import numpy as np
        import sounddevice as sd
    except ImportError:
        return
    rate = 22050
    notes = (660, 880) if rising else (880, 660)
    parts = []
    for freq in notes:
        t = np.linspace(0, 0.08, int(rate * 0.08), endpoint=False)
        env = np.minimum(1, np.minimum(t, 0.08 - t) * 60)
        parts.append(0.25 * env * np.sin(2 * np.pi * freq * t))
    sd.play(np.concatenate(parts).astype(np.float32), rate)
    sd.wait()
