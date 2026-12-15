<!-- rulesync:managed:v1 | source: .rulesync/rules.md | sha256: 4a408a9a9d82533274f39c1ec220d6a78ef89bf9e73f3e6b8837417d8e0ef421 | DO NOT EDIT -->

# rulesync Engineering & Architecture Rules

## Architecture & Module Boundaries
- Keep `src/rulesync/` strictly limited to 5 core Python modules (`__init__.py`, `adapters.py`, `config.py`, `engine.py`, `cli.py`) plus `py.typed`.
- Maintain Python 3.10+ compatibility with full type annotations (`from __future__ import annotations`) and clean PEP 8 formatting.
- Preserve the single runtime third-party dependency contract: only `pyyaml>=6.0,<7.0` is allowed at runtime; CLI parsing (`argparse`) and terminal rendering (`NO_COLOR` / TTY ANSI stream output) use the Python standard library exclusively.
- Keep slow-path modules (`difflib`, `tempfile`, `PurePosixPath`) lazily imported inside functions so steady-state `rulesync --version` and `rulesync check` cold starts remain minimal.

## Data-Driven Adapters & Serialization
- Declare built-in AI tool targets as immutable `TargetSpec` entries in `ADAPTER_REGISTRY` (`src/rulesync/adapters.py`); do not reintroduce deep adapter class hierarchies or empty subclasses.
- Keep managed markers strictly position-anchored (line 1 for standard Markdown targets; the line immediately following closing `---` for YAML frontmatter targets) with lossless percent-encoding for delimiters and non-ASCII whitespace.
- Serialize Cursor `.mdc` frontmatter via single-line double-quoted YAML scalars (`globs:` when `None`, `globs: []` when empty list) and verify lossless round-tripping under `yaml.safe_load`.

## Filesystem Safety, Atomicity & Encoding
- Anchor `project_root` strictly to the parent directory of `--config / -c` (never assume `Path.cwd()`).
- Validate every path component (`config`, `source`, `--from`, and all target `output` paths) lexically within `project_root` and via `os.lstat` so symlinks, reparse points, directories, and path collisions are always rejected.
- Write all generated files in pure binary UTF-8 with LF (`\n`) line endings and no BOM via `write_utf8_lf` (sibling temporary file + `os.chmod` honoring existing `st_mode & 0o777` or `0o666 & ~umask` + atomic `os.replace`, unlinking temp files on any exception).
- Short-circuit `check` and idempotent `sync` via `actual_bytes == expected_bytes` after `os.lstat` regular-file verification so unchanged targets never trigger redundant disk writes or `mtime` churn.

## Verification & Dogfooding Workflow
- Edit `.rulesync/rules.md` as the Single Source of Truth — never hand-edit generated `AGENTS.md` or `CLAUDE.md`; run `rulesync sync` and verify with `rulesync check --diff`.
- Run `pytest -v` (covering unit, CLI E2E, and `hypothesis` property-based tests) for every code or schema change.
- Run `python scripts/bench.py` when modifying hot paths or imports to verify cold-start latency, `sys.modules` footprint, SLOC, and engine throughput empirically.
