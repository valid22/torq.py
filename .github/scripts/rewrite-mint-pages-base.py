#!/usr/bin/env python3
"""Replace a Mintlify export --base-path sentinel with the GitHub Pages project path.

Mintlify accepts base paths with [A-Za-z0-9_-] only, so `/torq.py` cannot be passed
to `mint export --base-path`. Export with a sentinel (default `/__TORQ_BASE__`), then
run this script so absolute asset/nav URLs match https://valid22.github.io/torq.py/.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

TEXT_SUFFIXES = {
    ".html",
    ".js",
    ".css",
    ".json",
    ".xml",
    ".txt",
    ".md",
    ".webmanifest",
    ".svg",
    ".map",
}


def rewrite_tree(root: Path, sentinel: str, base: str) -> int:
    if not sentinel.startswith("/") or sentinel == "/":
        raise SystemExit(f"sentinel must be an absolute path prefix, got {sentinel!r}")
    if not base.startswith("/") or base == "/":
        raise SystemExit(f"base must be an absolute path prefix, got {base!r}")

    changed = 0
    leftovers = 0
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        raw = path.read_bytes()
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        if sentinel not in text:
            continue
        new = text.replace(sentinel, base)
        path.write_text(new, encoding="utf-8")
        changed += 1
        leftovers += new.count(sentinel)

    if leftovers:
        raise SystemExit(f"rewrite left {leftovers} sentinel occurrence(s)")
    print(f"rewrote {changed} files: {sentinel} -> {base}")
    return changed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site_dir", type=Path, help="Unzipped mint export directory")
    parser.add_argument(
        "--sentinel",
        default="/__TORQ_BASE__",
        help="Base path passed to mint export (default: /__TORQ_BASE__)",
    )
    parser.add_argument(
        "--base",
        default="/torq.py",
        help="GitHub Pages project path (default: /torq.py)",
    )
    args = parser.parse_args()
    if not args.site_dir.is_dir():
        raise SystemExit(f"not a directory: {args.site_dir}")
    rewrite_tree(args.site_dir, args.sentinel, args.base)


if __name__ == "__main__":
    main()
