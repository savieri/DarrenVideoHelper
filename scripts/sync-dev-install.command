#!/bin/bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
case "${1:-}" in
  --package) exec "$ROOT/build-macos-package.command" ;;
  --install-native) exec "$ROOT/install.command" --no-open --non-interactive ;;
  *) echo "用 --package 构建完整包，或用 --install-native 执行带自检的版本化安装。此脚本不再覆盖旧 beta 目录。" >&2; exit 2 ;;
esac
