#!/bin/bash
set -euo pipefail
PACKAGE_ROOT="$(cd "$(dirname "$0")" && pwd)"
exec "$PACKAGE_ROOT/native/runtime/bin/python3" "$PACKAGE_ROOT/scripts/install-macos.py" --unregister "$@"
