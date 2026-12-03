"""torqpy setup — optional native extensions via setuptools Extension.

Default ``pip install`` / ``python -m build`` produces a pure-Python artifact
(sources for ``_vm`` / ``_audio`` ship as package data).

Compile both extensions when:

* ``CIBUILDWHEEL=1`` (release binary wheels), or
* ``TORQ_NATIVE=1`` (source installs with the ``[native]`` extra).

Binary wheels from PyPI already include ``_vm`` and ``_audio`` on supported
platforms. From an sdist / git tree::

    TORQ_NATIVE=1 pip install 'torqpy[native]'

Needs a C++17 compiler, Python headers, and PortAudio (for ``_audio`` / live I/O).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from setuptools import Extension, setup

ROOT = Path(__file__).parent.resolve()
NATIVE = ROOT / "torq" / "native"
STK_INC = NATIVE / "stk" / "include"
STK_SRC = sorted((NATIVE / "stk" / "src").glob("*.cpp"))


def _want_native() -> bool:
    if os.environ.get("CIBUILDWHEEL"):
        return True
    raw = os.environ.get("TORQ_NATIVE", "").strip().lower()
    return raw in ("1", "true", "yes", "all", "native")


def _portaudio_args() -> tuple[list[str], list[str], list[str]]:
    """Include dirs, library dirs, and libraries for PortAudio."""
    include_dirs: list[str] = []
    library_dirs: list[str] = []
    libraries = ["portaudio"]

    for key, bucket in (
        ("PORTAUDIO_INCLUDE_DIR", include_dirs),
        ("PORTAUDIO_LIBRARY_DIR", library_dirs),
    ):
        val = os.environ.get(key, "").strip()
        if val:
            bucket.append(val)

    if sys.platform == "darwin":
        for prefix in ("/opt/homebrew", "/usr/local"):
            inc = Path(prefix) / "include"
            lib = Path(prefix) / "lib"
            if (inc / "portaudio.h").exists() and str(inc) not in include_dirs:
                include_dirs.append(str(inc))
            if lib.exists() and str(lib) not in library_dirs:
                library_dirs.append(str(lib))

    return include_dirs, library_dirs, libraries


def _ext_modules() -> list[Extension]:
    if not _want_native():
        return []

    compile_args = ["/std:c++17"] if sys.platform == "win32" else ["-std=c++17"]
    pa_inc, pa_libdirs, pa_libs = _portaudio_args()

    return [
        Extension(
            "torq._vm",
            sources=[str(NATIVE / "vm.cpp")],
            language="c++",
            extra_compile_args=compile_args,
        ),
        Extension(
            "torq._audio",
            sources=[str(NATIVE / "audio.cpp"), *[str(p) for p in STK_SRC]],
            include_dirs=[str(STK_INC), *pa_inc],
            library_dirs=pa_libdirs,
            libraries=pa_libs,
            language="c++",
            extra_compile_args=compile_args,
        ),
    ]


setup(ext_modules=_ext_modules())
