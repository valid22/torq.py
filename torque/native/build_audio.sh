#!/usr/bin/env bash
# Build torque._audio with vendored STK + optional PortAudio.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
EXT="$(python3-config --extension-suffix)"
INC="$(python3-config --includes)"
STK_INC="-Itorque/native/stk/include"
STK_SRC=(torque/native/stk/src/*.cpp)
# shellcheck disable=SC2086
g++ -std=c++17 -O2 -shared -fPIC $INC $STK_INC \
  -o "torque/_audio${EXT}" \
  torque/native/audio.cpp \
  ${STK_SRC[@]} \
  $(pkg-config --libs portaudio-2.0 2>/dev/null || echo -lportaudio)
echo "built torque/_audio${EXT}"
