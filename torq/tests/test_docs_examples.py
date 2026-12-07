"""Execute runnable Python fences from ``docs/`` so Mintlify snippets cannot rot.

Each fence runs in isolation with the file’s import-only prelude prepended when
needed (see ``docs_examples.extract_examples``). Opt out with
``# torq-example-skip`` on the first line.

Audio / MIDI optional deps skip when missing; CI builds native and installs
``mido`` so those paths still run on PRs.

``XFAIL_EXAMPLES`` lists known incomplete narrative fragments and docs/API
mismatches by ``path::index`` until the matching domain/docs PR clears them.
"""

from __future__ import annotations

import os
import signal
import traceback
from pathlib import Path

import pytest

from torq.tests.docs_examples import (
    DocExample,
    audio_available,
    extract_examples,
    midi_available,
)

EXAMPLES = extract_examples()
RUNNABLE = [e for e in EXAMPLES if e.skip_reason is None]
SKIPPED = [e for e in EXAMPLES if e.skip_reason is not None]

# Seconds per fence. Unbounded ``clock.run()`` after ``@every`` / ``while True``
# must not hang CI.
EXAMPLE_TIMEOUT_S = 3

# test_id -> reason (domain/docs PR should clear these as fences are fixed)
XFAIL_EXAMPLES: dict[str, str] = {
    # --- core ---
    "docs/strongly-timed-python.md::3": "core: fence assumes prior `hits` binding",
    "docs/strongly-timed-python.md::4": "core: fence assumes prior `clock`/`log`/`now`",
    "docs/strongly-timed-python.md::5": "core: narrative fragment (yield outside function)",
    "docs/torq-examples.md::11": "core: continuation assumes prior `junnu_metro`",
    "docs/reference/types.mdx::1": "core: Dur(str) is not supported",
    "docs/reference/cues.mdx::1": "midi: lane fragment assumes prior `cues`/`midi`",
    # --- sim ---
    "docs/torq-examples.md::5": "sim: continuation assumes prior `clock`",
    # --- midi ---
    "docs/torq-cues.md::4": "midi: continuation assumes prior schedule/`has_mido`",
    "docs/torq-cues.md::5": "midi: stub assert fragment assumes prior schedule run",
    "docs/torq-cues.md::6": "midi: continuation assumes prior schedule",
    "docs/torq-cues.md::7": "midi: continuation assumes prior schedule",
    "docs/torq-cues.md::8": "midi: continuation assumes prior schedule",
    "docs/torq-examples.md::12": "midi: continuation missing Clock in accumulated imports",
    "docs/torq-examples.md::13": "midi: my_port live backend placeholder not defined",
    # --- lab ---
    "docs/torq-lab.md::3": "lab: continuation assumes prior `proto`",
    "docs/torq-lab.md::4": "lab: continuation assumes prior `clock`",
    "docs/torq-lab.md::6": "lab: continuation assumes prior imports/`ms`",
    "docs/torq-lab.md::7": "lab: continuation assumes prior `proto`",
    "docs/torq-lab.md::8": "lab: continuation assumes prior `proto`",
    "docs/torq-lab.md::9": "lab: continuation assumes prior `session`",
    "docs/torq-lab.md::10": "lab: continuation assumes prior `clock`",
    "docs/torq-lab.md::12": "lab: continuation assumes prior `clock`",
    "docs/reference/lab.mdx::1": "lab: Protocol(driver=...) docs/API mismatch",
}


class _ExampleTimeout(Exception):
    pass


def _should_skip_live_audio(source: str) -> bool:
    live_markers = ("has_output_device", "play_while", "engine.start(", ".start()")
    if not any(m in source for m in live_markers):
        return False
    try:
        from torq.audio import has_output_device

        return not bool(has_output_device())
    except Exception:
        return True


def _assert_non_silent_buf(example: DocExample, ns: dict) -> None:
    if not example.requires_audio:
        return
    if not any(tok in example.source for tok in ("render_while", "render_dur", ".render(")):
        return
    buf = ns.get("buf")
    if buf is None:
        return
    try:
        import numpy as np

        arr = np.asarray(buf)
        peak = float(np.max(np.abs(arr))) if arr.size else 0.0
    except Exception:
        try:
            peak = max(abs(float(x)) for x in buf)
        except Exception:
            peak = 0.0
    assert peak > 1e-4, f"{example.test_id}: rendered buffer is silent (peak={peak})"


def _run_with_timeout(source: str, filename: str, ns: dict, seconds: int) -> None:
    if hasattr(signal, "SIGALRM"):

        def _handle(_signum, _frame):
            raise _ExampleTimeout(f"exceeded {seconds}s")

        prev = signal.signal(signal.SIGALRM, _handle)
        signal.setitimer(signal.ITIMER_REAL, seconds)
        try:
            exec(compile(source, filename, "exec"), ns, ns)
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, prev)
    else:  # pragma: no cover - Windows CI may lack SIGALRM
        exec(compile(source, filename, "exec"), ns, ns)


@pytest.mark.parametrize("example", RUNNABLE, ids=[e.test_id for e in RUNNABLE])
def test_docs_example(example: DocExample, tmp_path: Path) -> None:
    if example.requires_audio and not audio_available():
        pytest.skip("torq._audio not built")
    if example.requires_midi and not midi_available():
        pytest.skip("mido not installed")
    if _should_skip_live_audio(example.source):
        pytest.skip("no audio output device for live example")

    xfail_reason = XFAIL_EXAMPLES.get(example.test_id)
    cwd = Path.cwd()
    os.chdir(tmp_path)
    try:
        ns: dict = {"__name__": "__torq_doc_example__", "__torq_tmp__": str(tmp_path)}
        try:
            _run_with_timeout(example.source, example.test_id, ns, EXAMPLE_TIMEOUT_S)
        except BaseException as exc:  # noqa: BLE001 — include SystemExit / timeout
            if xfail_reason:
                pytest.xfail(f"{xfail_reason} ({type(exc).__name__}: {exc})")
            raise AssertionError(
                f"docs example failed: {example.test_id} ({example.domain})\n"
                f"{type(exc).__name__}: {exc}\n--- source ---\n{example.source}\n"
                f"--- traceback ---\n{traceback.format_exc()}"
            ) from exc

        if xfail_reason:
            pytest.fail(
                f"{example.test_id} listed in XFAIL_EXAMPLES ({xfail_reason}) "
                "but passed — remove the xfail entry"
            )
        _assert_non_silent_buf(example, ns)
    finally:
        os.chdir(cwd)


def test_docs_example_inventory_not_empty() -> None:
    assert EXAMPLES, "no docs Python fences found under docs/"
    assert RUNNABLE, "no runnable docs examples after filtering import-only / skips"


def test_xfail_catalog_ids_exist() -> None:
    known = {e.test_id for e in EXAMPLES}
    missing = sorted(set(XFAIL_EXAMPLES) - known)
    assert not missing, f"XFAIL_EXAMPLES ids not found in docs inventory: {missing}"


@pytest.mark.parametrize("example", SKIPPED, ids=[e.test_id for e in SKIPPED])
def test_docs_example_skip_catalogued(example: DocExample) -> None:
    assert example.skip_reason
