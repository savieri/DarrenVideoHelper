#!/bin/bash
set -euo pipefail
PACKAGE_ROOT="$(cd "$(dirname "$0")" && pwd)"
if [[ "$(uname -s)" != Darwin || "$(uname -m)" != arm64 ]]; then
  echo "此安装包需要 Apple Silicon Mac。" >&2
  exit 1
fi
MACOS_VERSION="$(/usr/bin/sw_vers -productVersion)"
MACOS_MAJOR="${MACOS_VERSION%%.*}"
if [[ "$MACOS_MAJOR" -lt 26 ]]; then
  echo "此包的内置运行库需要 macOS 26 或更新版本。当前：$MACOS_VERSION。" >&2
  exit 1
fi
exec "$PACKAGE_ROOT/native/runtime/bin/python3" "$PACKAGE_ROOT/scripts/install-macos.py" "$@"
