"""JAB main loop and command line."""

from __future__ import annotations

import argparse
import re
import sys
import time

from jab import __version__
from jab import config as configmod
from jab.commands import Reply, Router

# Things Whisper tends to "hear" in silence or in the wake chime.
HALLUCINATIONS = {"", "you", "thank you", "thanks for watching", "bye", "so", "okay"}


class Assistant:
    def __init__(self, cfg, speak: bool = True):
        from jab.speech import Speaker

        self.cfg = cfg
        self.router = Router(cfg)
        self.speaker = Speaker(cfg) if speak else None
        self._brain = None

    @property
    def brain(self):
        if self._brain is None:
            from jab.brain import make_brain

            self._brain = make_brain(self.cfg)
        return self._brain

    def say(self, text: str) -> None:
        if self.speaker:
            self.speaker.say(text)
        elif text:
            print(f"JAB: {text}", flush=True)

    def respond(self, text: str) -> bool:
        """Handle one request. Returns False when the user asked JAB to quit."""
        print(f"You: {text}", flush=True)
        reply: Reply = self.router.handle(text)
        if reply.reset_memory and self._brain:
            self._brain.reset()
        if reply.handled:
            self.say(reply.say)
            return not reply.quit
        start = time.monotonic()
        for n, sentence in enumerate(self.brain.ask(text)):
            if n == 0:
                print(f"[jab] first words after {time.monotonic() - start:.1f}s", flush=True)
            self.say(sentence)
        return True

    def run_text(self) -> int:
        print("JAB text mode. Type a request, or Ctrl+D to quit.")
        try:
            while True:
                line = input("> ").strip()
                if line and not self.respond(line):
                    return 0
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

    def run_voice(self) -> int:
        from collections import deque

        import numpy as np

        from jab.listen import BLOCK_SECONDS, Microphone, Recorder, Transcriber, WakeWord, \
            confirms_wake
        from jab.speech import chime

        lc = self.cfg["listen"]
        wc = self.cfg["wake"]
        rate = int(lc["sample_rate"])
        print("[jab] loading models...", flush=True)
        wake = WakeWord(wc["model_path"], wc["phrases"], rate)
        stt = Transcriber(self.cfg)
        recorder = Recorder(self.cfg)
        print(f"[jab] ready. Say \"{wc['phrases'][0]}\".", flush=True)

        verify = bool(wc.get("verify", True))
        recent: deque[bytes] = deque(maxlen=int(2.5 / BLOCK_SECONDS))  # audio before the wake

        with Microphone(rate, lc["device"] or None) as mic:
            while True:
                block = mic.read()
                if block is None:
                    continue
                recent.append(block)
                if not wake.heard(block):
                    recorder.observe_idle(block)
                    continue
                if verify:
                    # Vosk is quick but easily fooled, so let Whisper check the last few seconds.
                    clip = np.frombuffer(b"".join(recent), np.int16).astype(np.float32) / 32768
                    heard = stt.transcribe(clip, prompt="")
                    if not confirms_wake(heard):
                        print(f"[jab] ignored false wake: {heard!r}", flush=True)
                        recent.clear()
                        wake.reset()
                        continue
                recent.clear()
                chime()
                audio = recorder.record(mic)
                t0 = time.monotonic()
                text = stt.transcribe(audio) if audio is not None else ""
                print(f"[jab] transcribed in {time.monotonic() - t0:.1f}s", flush=True)
                if re.sub(r"[^a-z ]", "", text.lower()).strip() in HALLUCINATIONS:
                    chime(rising=False)
                else:
                    try:
                        keep_going = self.respond(text)
                    except Exception as e:  # keep listening whatever went wrong
                        print(f"[jab] error: {e!r}", file=sys.stderr, flush=True)
                        self.say("Sorry, something went wrong.")
                        keep_going = True
                    if not keep_going:
                        return 0
                mic.flush()
                wake.reset()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="jab", description="JAB voice assistant")
    p.add_argument("--config", help="path to config.toml (default ~/.config/jab/config.toml)")
    p.add_argument("--text", action="store_true", help="type requests instead of speaking")
    p.add_argument("--quiet", action="store_true", help="print replies instead of speaking them")
    p.add_argument("--say", metavar="TEXT", help="speak TEXT and exit (tests the voice)")
    p.add_argument("--ask", metavar="TEXT", help="handle one request and exit")
    p.add_argument("--list-apps", action="store_true", help="show the apps JAB can open")
    p.add_argument("--find-app", metavar="NAME", help="show which app a spoken name matches")
    p.add_argument("--models", action="store_true",
                   help="list the chat models your [llm] provider offers (nvidia/openai)")
    p.add_argument("--fastest", action="store_true",
                   help="time the available models and switch auto mode to the fastest")
    p.add_argument("--version", action="version", version=f"jab {__version__}")
    args = p.parse_args(argv)

    cfg = configmod.load(args.config)

    if args.list_apps or args.find_app:
        from jab import apps

        app_list = apps.load_apps()
        if args.find_app:
            a = apps.find_app(args.find_app, app_list, cfg["apps"]["aliases"])
            print(f"{a.name}  ({a.id})  ->  {' '.join(a.command())}" if a else "no match")
        else:
            for a in sorted(app_list, key=lambda a: a.name.lower()):
                if not a.no_display:
                    print(f"{a.name:40} {a.id}")
        return 0

    if args.fastest:
        from jab.brain import make_brain

        b = make_brain(cfg)
        if not hasattr(b, "benchmark"):
            print("--fastest works with provider nvidia or openai")
            return 1
        print("Timing how long each model takes to start answering...")
        b.benchmark()
        if cfg[cfg["llm"]["provider"]]["model"] != "auto":
            print("Note: your config.toml sets a model by name, so remove that line "
                  "(or set model = \"auto\") to use the fastest one.")
        print(f"JAB will use {b.model}. Restart it: systemctl --user restart jab")
        return 0

    if args.models:
        from jab.brain import make_brain

        b = make_brain(cfg)
        if not hasattr(b, "available_models"):
            print("--models works with provider nvidia or openai")
            return 1
        for m in b.available_models():
            print(m)
        return 0

    jab = Assistant(cfg, speak=not args.quiet)
    if args.say:
        jab.say(args.say)
        return 0
    if args.ask:
        jab.respond(args.ask)
        return 0
    if args.text:
        return jab.run_text()
    try:
        return jab.run_voice()
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
