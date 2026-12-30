#!/bin/bash
set -euo pipefail

app_dir="$(cd "$(dirname "$0")" && pwd)"
workspace_dir="$(cd "$app_dir/../.." && pwd)"
runtime_dir="${AFTERIMAGE_RUNTIME:-$app_dir/.afterimage}"
if [[ -z "${AFTERIMAGE_RUNTIME:-}" && -x "$workspace_dir/work/venv/bin/python" &&
      -d "$workspace_dir/work/models/hub/models--google--siglip2-base-patch16-224" ]]; then
  runtime_dir="$workspace_dir/work"
fi
port="${AFTERIMAGE_PORT:-8765}"
if curl -fsS --max-time 2 "http://127.0.0.1:$port/" 2>/dev/null | grep -Fq '<title>Afterimage'; then
  printf 'Afterimage is already running at http://127.0.0.1:%s\n' "$port"
  exit 0
fi

mkdir -p "$runtime_dir"
if [[ ! -x "$runtime_dir/venv/bin/python" ]]; then
  python3 -m venv "$runtime_dir/venv"
fi
if ! "$runtime_dir/venv/bin/python" -c 'import importlib.util as u; assert all(u.find_spec(s) for s in ("torch", "transformers", "PIL", "imageio_ffmpeg", "scenedetect", "cv2", "qdrant_client"))' 2>/dev/null; then
  "$runtime_dir/venv/bin/python" -m pip install -r "$app_dir/requirements.txt"
fi

export HF_HOME="${HF_HOME:-$runtime_dir/models}"
export PYTHONPYCACHEPREFIX="${PYTHONPYCACHEPREFIX:-$runtime_dir/pycache}"
exec "$runtime_dir/venv/bin/python" "$app_dir/app.py" --cache "$runtime_dir/index" --port "$port"
