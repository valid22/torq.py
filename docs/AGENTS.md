# torq.py docs agent notes

- Brand is **torq.py**. PyPI package is `torqpy`. Python import is `torq` (never `torqpy` or `torque`).
- Narrative examples may use junnu and Laddu in-world. Do not label pages as “narrated by” them.
- Capability-first: lead with torq.py’s timing model. Peers (ChucK, etc.) are related work only, never the headline.
- Prefer `while` / `yield` and `await (~d)` as first-class; shortcuts are additions, not replacements.
- `yield <sporkable>` / `await <sporkable>` (`@shred` wrappers for await) is spork sugar returning the `Shred`; keep explicit `spork` and unary `+`.
- Shared is a thin typed value/event bus on the logical clock — not a PySim/SimPy capacity Store or Resource.
- Prefer shred ergonomics (errors, join/wait, cancel/unspork, ShredGroup scopes) over a second DES process API.
- Keep product facts aligned with `docs/api.md`, `llms.txt`, and the public `__all__` in `torq/__init__.py`.
