#!/usr/bin/env bash
set -euo pipefail

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "This setup script is macOS only."
  exit 1
fi

if ! command -v brew >/dev/null 2>&1; then
  echo "Install Homebrew from https://brew.sh then re-run this script."
  exit 1
fi

if ! command -v ffmpeg >/dev/null 2>&1; then
  if brew list ffmpeg >/dev/null 2>&1; then
    :
  else
    brew install ffmpeg
  fi
fi

if ! command -v uv >/dev/null 2>&1; then
  brew install uv
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "${REPO_ROOT}"

if [[ "$(uname -m)" == "arm64" ]]; then
  uv sync --extra mac || uv sync
else
  uv sync
fi

MODEL_PATH=".cache/models/face_landmarker.task"
if [[ ! -f "${MODEL_PATH}" ]]; then
  mkdir -p .cache/models
  if uv run python -c "
from reel_factory.analyze import _ensure_face_landmarker_model
_ensure_face_landmarker_model()
" 2>/dev/null; then
    :
  else
    URL="https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task"
    curl -fsSL --retry 2 --max-time 120 -o "${MODEL_PATH}.tmp" "${URL}"
    mv "${MODEL_PATH}.tmp" "${MODEL_PATH}"
  fi
fi

mkdir -p assets/sfx
if [[ ! -f assets/sfx/whoosh.wav ]]; then
  ffmpeg -y -hide_banner -loglevel error -f lavfi -i "sine=frequency=440:duration=0.15" \
    -af "volume=0.05" assets/sfx/whoosh.wav
fi
if [[ ! -f assets/sfx/pop.wav ]]; then
  ffmpeg -y -hide_banner -loglevel error -f lavfi -i "anoisesrc=d=0.08:c=pink" \
    -af "volume=0.03" assets/sfx/pop.wav
fi

if uv run reel doctor; then
  printf '\033[32mReady! Open this folder in Antigravity IDE and type /make-reel\033[0m\n'
else
  echo "reel doctor reported issues—fix them and re-run this script."
  exit 1
fi