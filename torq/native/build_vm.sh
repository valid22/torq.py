#!/usr/bin/env bash
# Build torq._vm (optional native sample clock).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
EXT="$(python3-config --extension-suffix)"
INC="$(python3-config --includes)"
# shellcheck disable=SC2086
g++ -std=c++17 -O2 -shared -fPIC $INC \
  -o "torq/_vm${EXT}" \
  torq/native/vm.cpp
echo "built torq/_vm${EXT}"
