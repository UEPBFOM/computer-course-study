#!/usr/bin/env bash
# Create <skill>/.venv and install the pipeline dependencies (macOS / Linux / WSL).
#   scripts/setup.sh [--with-openai-whisper]
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
skill_root="$(dirname "$script_dir")"
venv="$skill_root/.venv"
python="$venv/bin/python"

if [ ! -x "$python" ]; then
    "${PYTHON:-python3}" -m venv "$venv"
fi

"$python" -m pip install --upgrade pip
"$python" -m pip install -r "$script_dir/requirements.txt"
if [ "${1:-}" = "--with-openai-whisper" ]; then
    "$python" -m pip install -r "$script_dir/requirements-optional.txt"
fi
if ! command -v ffmpeg >/dev/null 2>&1; then
    echo "warning: ffmpeg/ffprobe not found on PATH; frame sampling and local media transcription need them (brew install ffmpeg / apt install ffmpeg)." >&2
fi
"$python" "$script_dir/ingest_video.py" --check
