#!/usr/bin/env bash
# Install JAB on an Arch based system (built for CachyOS + niri).
# Usage: ./install.sh            install or update
#        ./install.sh --enable   also start JAB with your desktop session
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/jab"
CONF="${XDG_CONFIG_HOME:-$HOME/.config}/jab"
VENV="$DATA/venv"
VOSK_MODEL="vosk-model-small-en-us-0.15"
PIPER_VOICE="en_US-lessac-medium"

say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }

if command -v pacman >/dev/null; then
    say "Installing system packages (sudo)"
    # portaudio: microphone/speaker access for Python; pipewire-alsa routes it through PipeWire
    # espeak-ng: fallback voice; wireplumber: wpctl for volume; playerctl: skip/pause music; wtype: Spotify like shortcut
    sudo pacman -S --needed --noconfirm python portaudio pipewire-alsa wireplumber espeak-ng playerctl wtype ydotool unzip curl
else
    say "pacman not found: install python, portaudio, espeak-ng, unzip and curl yourself"
fi

say "Creating Python environment in $VENV"
mkdir -p "$DATA/models" "$DATA/voices" "$CONF" "$HOME/.local/bin"
python -m venv "$VENV"
"$VENV/bin/pip" install --quiet --upgrade pip
"$VENV/bin/pip" install --quiet -e "$REPO"
ln -sf "$VENV/bin/jab" "$HOME/.local/bin/jab"

if [ ! -d "$DATA/models/$VOSK_MODEL" ]; then
    say "Downloading wake word model ($VOSK_MODEL, about 40 MB)"
    tmp="$(mktemp -d)"
    curl -fL --progress-bar -o "$tmp/model.zip" "https://alphacephei.com/vosk/models/$VOSK_MODEL.zip"
    unzip -q "$tmp/model.zip" -d "$DATA/models"
    rm -rf "$tmp"
fi

if [ ! -f "$DATA/voices/$PIPER_VOICE.onnx" ]; then
    say "Downloading Piper voice ($PIPER_VOICE, about 60 MB)"
    "$VENV/bin/python" -m piper_tts.download_voices "$PIPER_VOICE" --download-dir "$DATA/voices"
fi

say "Downloading speech to text model (Whisper base.en, about 150 MB)"
"$VENV/bin/python" -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8')"

if [ ! -f "$CONF/config.toml" ]; then
    cp "$REPO/config.example.toml" "$CONF/config.toml"
    say "Wrote $CONF/config.toml"
fi
if [ ! -f "$CONF/env" ]; then
    printf '%s\n' \
        '# Fill in the key for the provider set in config.toml [llm].' \
        '# Claude (paid): https://platform.claude.com/settings/keys' \
        'ANTHROPIC_API_KEY=' \
        '# NVIDIA (free tier): https://build.nvidia.com, click "Get API Key"' \
        'NVIDIA_API_KEY=' > "$CONF/env"
    chmod 600 "$CONF/env"
    say "Wrote $CONF/env  <- put your API key in here"
fi

mkdir -p "$HOME/.config/systemd/user"
sed "s|@JAB@|$VENV/bin/jab|" "$REPO/systemd/jab.service" > "$HOME/.config/systemd/user/jab.service"
systemctl --user daemon-reload

if [ "${1:-}" = "--enable" ]; then
    systemctl --user enable --now jab.service
    say "JAB is running. Logs: journalctl --user -u jab -f"
else
    say "Done. Try it:   jab --text        (type instead of talk)"
    say "                jab               (say \"hey JAB\")"
    say "Run at login:   systemctl --user enable --now jab"
fi
