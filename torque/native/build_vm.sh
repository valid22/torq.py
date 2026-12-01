#!/usr/bin/env bash
# Build torque._vm (optional native sample clock).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
EXT="$(python3-config --extension-suffix)"
INC="$(python3-config --includes)"
# shellcheck disable=SC2086
g++ -std=c++17 -O2 -shared -fPIC $INC \
  -o "torque/_vm${EXT}" \
  torque/native/vm.cpp
echo "built torque/_vm${EXT}"
