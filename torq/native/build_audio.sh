#!/usr/bin/env bash
# Convenience wrapper: build torq._audio in-place (same objects as setuptools Extension).
# Preferred install path: TORQ_NATIVE=1 pip install 'torqpy[native]'
# Needs PortAudio (e.g. portaudio19-dev / brew install portaudio).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
EXT="$(python3-config --extension-suffix)"
INC="$(python3-config --includes)"
STK_INC="-Itorq/native/stk/include"
STK_SRC=(torq/native/stk/src/*.cpp)
# shellcheck disable=SC2086
g++ -std=c++17 -O2 -shared -fPIC $INC $STK_INC \
  -o "torq/_audio${EXT}" \
  torq/native/audio.cpp \
  ${STK_SRC[@]} \
  $(pkg-config --libs portaudio-2.0 2>/dev/null || echo -lportaudio)
echo "built torq/_audio${EXT}"
