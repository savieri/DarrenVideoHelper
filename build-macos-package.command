#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
exec "$ROOT/native/runtime/bin/python3" "$ROOT/scripts/package-macos.py" "$@"
