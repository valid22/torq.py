"""Extract and classify runnable Python fences from Mintlify / docs/.

Used by ``test_docs_examples.py``. Fences may opt out with a first-line
comment ``# torq-example-skip`` (optional reason after). Import-only fences
are treated as file-level preludes for later snippets in the same file.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_ROOT = REPO_ROOT / "docs"

_FENCE_RE = re.compile(r"```(?:python|py)\n(.*?)```", re.DOTALL | re.IGNORECASE)
_SKIP_RE = re.compile(r"^\s*#\s*torq-example-skip\b(.*)$", re.IGNORECASE)
_DOMAIN_HINTS = (
    ("audio", ("torq.audio", "AudioEngine", "write_wav", "play_buf", "has_output_device")),
    ("midi", ("torq.cues", "CueClock", "MidiSink", "mido")),
    ("sim", ("SimClock", "torq.sim")),
    ("lab", ("torq.lab", "LabEngine", "Protocol", "Session")),
)


@dataclass(frozen=True)
class DocExample:
    """One docs Python fence, ready to exec or skip with a reason."""

    path: str  # repo-relative posix path
    index: int
    source: str
    domain: str
    skip_reason: str | None = None
    requires_audio: bool = False
    requires_midi: bool = False

    @property
    def test_id(self) -> str:
        return f"{self.path}::{self.index}"


def _is_import_only(source: str) -> bool:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return False
    if not tree.body:
        return True
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            # module docstring-only
            continue
        return False
    return True


def _skip_reason(source: str) -> str | None:
    for line in source.splitlines()[:5]:
        m = _SKIP_RE.match(line)
        if m:
            reason = m.group(1).strip(" :#-")
            return reason or "marked torq-example-skip"
    return None


def _classify_domain(source: str) -> str:
    for domain, hints in _DOMAIN_HINTS:
        if any(h in source for h in hints):
            return domain
    return "core"


def _needs_prelude(source: str) -> bool:
    """True when the fence looks like a continuation (no imports, uses Clock)."""
    if _import_lines(source):
        return False
    return bool(
        re.search(
            r"\b(Clock|SimClock|AudioEngine|spork|now|ms|second|Protocol|Session)\b",
            source,
        )
    )


def iter_doc_files() -> list[Path]:
    files = sorted(DOCS_ROOT.rglob("*.md")) + sorted(DOCS_ROOT.rglob("*.mdx"))
    return [p for p in files if p.is_file()]


def _import_lines(source: str) -> list[str]:
    """Return ``import`` / ``from … import`` lines from ``source`` (best-effort)."""
    lines: list[str] = []
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return lines
    for node in tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            segment = ast.get_source_segment(source, node)
            if segment:
                lines.append(segment)
    return lines


def extract_examples() -> list[DocExample]:
    """Parse all docs Python fences into ``DocExample`` rows."""
    examples: list[DocExample] = []
    for path in iter_doc_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        text = path.read_text(encoding="utf-8")
        fences = _FENCE_RE.findall(text)
        # Accumulate import lines across the file so continuations can run
        # without replaying prior executable state (avoids hung ``@every`` clocks).
        import_prelude_lines: list[str] = []
        for index, raw in enumerate(fences):
            source = raw.strip("\n")
            skip = _skip_reason(source)
            for line in _import_lines(source):
                if line not in import_prelude_lines:
                    import_prelude_lines.append(line)
            prelude = "\n".join(import_prelude_lines)

            if skip is None and _is_import_only(source):
                examples.append(
                    DocExample(
                        path=rel,
                        index=index,
                        source=source,
                        domain=_classify_domain(source),
                        skip_reason="import-only prelude",
                        requires_audio="torq.audio" in source or "AudioEngine" in source,
                        requires_midi="torq.cues" in source or "mido" in source,
                    )
                )
                continue

            body = source
            if prelude and _needs_prelude(source):
                body = prelude + "\n\n" + source

            domain = _classify_domain(body)
            requires_audio = domain == "audio" or "AudioEngine" in body or "torq.audio" in body
            requires_midi = domain == "midi" or "torq.cues" in body
            examples.append(
                DocExample(
                    path=rel,
                    index=index,
                    source=body,
                    domain=domain,
                    skip_reason=skip,
                    requires_audio=requires_audio,
                    requires_midi=requires_midi,
                )
            )
    return examples


def audio_available() -> bool:
    try:
        from torq import _audio  # noqa: F401

        return True
    except ImportError:
        return False


def midi_available() -> bool:
    try:
        import mido  # noqa: F401

        return True
    except ImportError:
        return False
