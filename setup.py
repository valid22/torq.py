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

# Local prefix used by cibuildwheel BEFORE_ALL_* scripts (never pass Windows
# backslash paths through CIBW_ENVIRONMENT — they get escape-eaten).
_DEFAULT_PA_PREFIX = ROOT / "portaudio-prefix"


def _want_native() -> bool:
    if os.environ.get("CIBUILDWHEEL"):
        return True
    raw = os.environ.get("TORQ_NATIVE", "").strip().lower()
    return raw in ("1", "true", "yes", "all", "native")


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _norm_path(val: str | Path) -> Path:
    """Parse a path from env/config without shell/YAML backslash escape damage.

    Accepts forward-slash Windows paths (``D:/a/...``) and ordinary POSIX paths.
    Relative paths resolve against the project root (cibuildwheel cwd-safe).
    """
    text = str(val).strip().strip('"').strip("'")
    # If a backslash path somehow arrives via the environment, neutralize escapes
    # before Path() / resolve(). Extension() then gets a real absolute path from
    # Python argv (backslashes are fine there — only env/YAML mangled them).
    text = text.replace("\\", "/")
    path = Path(text)
    if not path.is_absolute():
        path = ROOT / path
    return path.resolve()


def _existing_dir(*candidates: Path) -> Path | None:
    for path in candidates:
        if path.is_dir():
            return path.resolve()
    return None


def _portaudio_prefix() -> Path | None:
    raw = os.environ.get("PORTAUDIO_PREFIX", "").strip()
    if raw:
        return _norm_path(raw)
    if _DEFAULT_PA_PREFIX.is_dir():
        return _DEFAULT_PA_PREFIX.resolve()
    return None


def _portaudio_args() -> tuple[list[str], list[str], list[str]]:
    """Include dirs, library dirs, and libraries for PortAudio."""
    include_dirs: list[str] = []
    library_dirs: list[str] = []
    libraries = ["portaudio"]

    # Explicit include/lib env vars — normalize then resolve (no raw ``\`` in env).
    for key, bucket in (
        ("PORTAUDIO_INCLUDE_DIR", include_dirs),
        ("PORTAUDIO_LIBRARY_DIR", library_dirs),
    ):
        val = os.environ.get(key, "").strip()
        if val:
            bucket.append(str(_norm_path(val)))

    prefix = _portaudio_prefix()
    if prefix is not None:
        inc = prefix / "include"
        if inc.is_dir() and str(inc) not in include_dirs:
            include_dirs.append(str(inc.resolve()))
        lib = _existing_dir(prefix / "lib" / "Release", prefix / "lib", prefix / "lib64")
        if lib is not None and str(lib) not in library_dirs:
            library_dirs.append(str(lib))

    if sys.platform == "darwin":
        for base in ("/opt/homebrew", "/usr/local"):
            inc = Path(base) / "include"
            lib = Path(base) / "lib"
            if (inc / "portaudio.h").exists() and str(inc) not in include_dirs:
                include_dirs.append(str(inc))
            if lib.exists() and str(lib) not in library_dirs:
                library_dirs.append(str(lib))

    # Windows cibuildwheel: static PortAudio (no DLL / delvewheel dependency).
    # Also honor PORTAUDIO_STATIC=1 for local source builds.
    use_static = _env_truthy("PORTAUDIO_STATIC") or (
        sys.platform == "win32" and bool(os.environ.get("CIBUILDWHEEL"))
    )
    if use_static and sys.platform == "win32":
        # Prefer the static target name when present; cmake may also emit
        # OUTPUT_NAME "portaudio" for the static lib alone.
        static_found = False
        for libdir in library_dirs:
            lib_path = Path(libdir)
            for name in ("portaudio_static.lib", "portaudio.lib"):
                if (lib_path / name).exists() or (lib_path / "Release" / name).exists():
                    libraries = ["portaudio_static"] if "static" in name else ["portaudio"]
                    static_found = True
                    break
            if static_found:
                break
        # Host deps that PortAudio's Windows backends need when linked statically.
        libraries = [*libraries, "winmm", "dsound", "ole32", "uuid"]

    return include_dirs, library_dirs, libraries


def _ext_modules() -> list[Extension]:
    if not _want_native():
        return []

    if sys.platform == "win32":
        # MSVC hides POSIX math constants (M_PI, M_SQRT1_2, …) unless
        # _USE_MATH_DEFINES is set before <cmath>/<math.h>. STK's BiQuad.h
        # uses M_SQRT1_2; cover all translation units the same way.
        compile_args = ["/std:c++17", "/D_USE_MATH_DEFINES"]
    else:
        compile_args = ["-std=c++17"]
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
