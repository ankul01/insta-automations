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
  brew install ffmpeg
fi

if ! ffmpeg -hide_banner -filters 2>/dev/null | grep -q lavfi; then
  echo "ffmpeg is missing lavfi filter support (required for SFX placeholders)." >&2
  exit 1
fi
if ! ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libx264; then
  echo "ffmpeg is missing libx264 encoder support." >&2
  exit 1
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
mkdir -p .cache/models

ensure_face_landmarker_model_file() {
  if [[ -f "${MODEL_PATH}" ]]; then
    return 0
  fi

  local lock_dir=".cache/models/.face_landmarker.download.lock"
  if ! mkdir "${lock_dir}" 2>/dev/null; then
    local waited=0
    while [[ ! -f "${MODEL_PATH}" ]] && [[ -d "${lock_dir}" ]] && (( waited < 180 )); do
      sleep 1
      waited=$((waited + 1))
    done
    if [[ -f "${MODEL_PATH}" ]]; then
      return 0
    fi
    echo "Timed out waiting for face landmarker model download." >&2
    return 1
  fi

  local tmp_path
  tmp_path="$(mktemp "${MODEL_PATH}.XXXXXX")"

  cleanup_model_download() {
    rm -f "${tmp_path}"
    rmdir "${lock_dir}" 2>/dev/null || true
  }
  trap cleanup_model_download EXIT

  if [[ -f "${MODEL_PATH}" ]]; then
    cleanup_model_download
    trap - EXIT
    return 0
  fi

  if uv run python -c "
from reel_factory.analyze import _ensure_face_landmarker_model
_ensure_face_landmarker_model()
"; then
    :
  elif [[ ! -f "${MODEL_PATH}" ]]; then
    # Fallback URL matches RF-03 reel_factory.analyze.FACE_LANDMARKER_URL
    local face_landmarker_url
    face_landmarker_url="$(
      uv run python -c "from reel_factory.analyze import FACE_LANDMARKER_URL; print(FACE_LANDMARKER_URL, end='')"
    )"
    if [[ "${face_landmarker_url}" != https://* ]]; then
      echo "Invalid face landmarker model URL." >&2
      return 1
    fi
    if ! curl -fsSL --proto =https --tlsv1.2 --retry 2 --max-time 120 \
      -o "${tmp_path}" "${face_landmarker_url}"; then
      echo "Failed to download face landmarker model." >&2
      return 1
    fi
    if ! mv -n "${tmp_path}" "${MODEL_PATH}"; then
      if [[ ! -f "${MODEL_PATH}" ]]; then
        echo "Failed to install face landmarker model." >&2
        return 1
      fi
    fi
  fi

  cleanup_model_download
  trap - EXIT

  if [[ ! -f "${MODEL_PATH}" ]]; then
    echo "Face landmarker model is missing after download." >&2
    return 1
  fi
}

ensure_face_landmarker_model_file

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