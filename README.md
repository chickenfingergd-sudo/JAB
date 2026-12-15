# JAB

A voice assistant for Linux. Say **"hey JAB"**, then a request:

- **"open Brave"**, "launch Steam", "open the file manager": JAB finds the app from its `.desktop` file and starts it.
- **"close Brave"** closes all of an app's windows, like clicking X (through niri). Also "close this window", "volume up", "mute", "what time is it".
- **"open a terminal and run cava"** (or "run btop in a terminal", "in the terminal run ls dash la") opens your terminal running that command, and leaves you at your shell afterwards. JAB won't run risky commands like `rm`, `sudo`, `mv` or `pacman` by voice.
- **Music**: "skip this song", "go to the previous song", "pause the music", "resume", "what song is this", "I like this song" / "add this song to my likes" (Spotify app; see below). Works with Spotify, browser tabs and any player that supports MPRIS, through `playerctl`.
- **Anything else**, like "how far away is the moon?", goes to an AI model (Claude by default, or NVIDIA's free API), and JAB reads the answer aloud. It remembers the conversation for a few minutes, so follow-up questions work.

Listening is offline: the wake word (Vosk) and speech to text (Whisper via faster-whisper) run on your machine. Only questions that aren't local commands are sent to the AI model. The voice is Piper (offline), with espeak-ng as a fallback.

Built for CachyOS (Arch) with the niri compositor, but it should work on any Linux desktop with PipeWire.

## Install

```sh
git clone https://github.com/chickenfingergd-sudo/JAB.git
cd JAB
./install.sh
```

The script installs the Arch packages (`python portaudio pipewire-alsa wireplumber espeak-ng playerctl wtype ydotool unzip curl`), creates a Python environment in `~/.local/share/jab/venv`, downloads the models (about 250 MB in total), links `jab` into `~/.local/bin`, and writes `~/.config/jab/config.toml` and `~/.config/jab/env`.

Then pick who answers your questions, in `~/.config/jab/config.toml`:

```toml
[llm]
provider = "nvidia"   # or "claude" (the default), or "openai" for a local Ollama
```

### Free option: NVIDIA

1. Sign in at https://build.nvidia.com (a free NVIDIA developer account) and click **Get API Key**. Keys start with `nvapi-`.
2. Put it in `~/.config/jab/env`: `NVIDIA_API_KEY=nvapi-...`
3. Set `provider = "nvidia"` as above. NVIDIA retires free models often, so by default (`[nvidia] model = "auto"`) JAB picks a live chat model and switches if one is retired. `jab --models` lists what's available if you want to choose one yourself, and `jab --fastest` times them on your key and switches to the quickest.

The free tier is rate limited and meant for trying things out. Some people get a 401 or 403 from chat requests even with a valid key; NVIDIA's forum says that account needs the "Public API Endpoints" permission turned on.

### Claude

JAB uses the Anthropic API (a Claude Console account, billed per use, separate from a claude.ai subscription). Either:

- **Sign in with your browser** using Anthropic's `ant` CLI: `go install github.com/anthropics/anthropic-cli/v2/cmd/ant@latest` (needs `sudo pacman -S go`), then `ant auth login`. Make sure it is Anthropic's `ant` and not Apache Ant (`which -a ant`). If Claude Code ever warns that its own `/login` is expiring, run `/login` there first, or it may switch to this sign-in and bill the Console account.
- **Or use an API key**: create one at https://platform.claude.com/settings/keys and put it in `~/.config/jab/env`:

  ```sh
  ANTHROPIC_API_KEY=sk-ant-...
  ```

  JAB reads that file itself, both as a service and from any terminal (bash, fish or zsh).

## Use

```sh
jab --text          # type requests instead of talking: good first test
jab --say "hello"   # test the voice
jab --find-app brave   # see which app a spoken name opens
jab --list-apps     # every app JAB knows about
jab                 # listen for "hey JAB"
```

To start JAB with your desktop session, as a systemd user service:

```sh
systemctl --user enable --now jab
journalctl --user -u jab -f    # see what it hears and says
```

Under niri, apps JAB opens are spawned by niri itself, so they keep running if JAB restarts.

## Liking songs on Spotify

Spotify's Web API now needs a Premium account to set up, so JAB likes songs the way you would: it briefly focuses the Spotify window, presses Spotify's Like shortcut (Alt+Shift+B), then switches you back. That shortcut toggles, so JAB remembers which songs it liked and won't un-like one by accident. It can't see songs you liked by hand, though, so asking it to like one of those will un-like it. "Unlike this song" works for songs JAB liked.

## Configure

Edit `~/.config/jab/config.toml` (see [config.example.toml](config.example.toml)). Useful settings:

- `[apps.aliases]`: names you say mapped to apps, e.g. `"music" = "spotify"`.
- `[commands]`: your own phrases mapped to shell commands, e.g. `"lock the screen" = "loginctl lock-session"`.
- `[wake] phrases`: add a variant if JAB misses "hey JAB", remove one if it wakes by accident.
- `[stt] model`: `tiny.en` is faster, `small.en` is more accurate.
- `[claude] model` and `effort`.

Restart after changes: `systemctl --user restart jab`.

## How it works

```
mic (PipeWire) -> Vosk, grammar limited to "hey jab"  --wake-->  chime
    -> record until you pause -> faster-whisper -> text
    -> local command router (jab/commands.py) -- open app / volume / time ...
    -> otherwise Claude (jab/brain.py), streamed sentence by sentence -> Piper -> speakers
```

| File | Job |
| --- | --- |
| `jab/listen.py` | microphone, wake word, recording, speech to text |
| `jab/commands.py` | local commands |
| `jab/apps.py` | finding and launching `.desktop` apps |
| `jab/brain.py` | Claude, with short-term conversation memory |
| `jab/speech.py` | Piper / espeak-ng voice and the wake chime |
| `jab/assistant.py` | main loop and command line |

## Troubleshooting

- **JAB never wakes up.** Run `jab` in a terminal and watch the output. Check your mic with `python -m sounddevice` (inside the venv: `~/.local/share/jab/venv/bin/python -m sounddevice`) and set `[listen] device`. Try adding phrases to `[wake] phrases`.
- **It keeps recording after I stop talking.** Raise `[listen] min_rms`.
- **"I couldn't find an app called ..."** Run `jab --find-app NAME` and add an alias.
- **Robotic voice.** The Piper voice didn't download; rerun `./install.sh`.

## Develop

```sh
~/.local/share/jab/venv/bin/pip install pytest
~/.local/share/jab/venv/bin/python -m pytest
```
