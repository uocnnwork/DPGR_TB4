#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 "$ROOT/tools/run_pi5_selective_live.py" --synthetic-pair --duration-s 180 "$@"
