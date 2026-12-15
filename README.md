# rulesync

Maintain a Single Source of Truth for your AI coding rules — deterministically generate and verify `CLAUDE.md`, `AGENTS.md`, Cursor `.mdc`, GitHub Copilot, Gemini, and Windsurf rule files from one Markdown source.

[![CI](https://github.com/llwwx/rulesync/actions/workflows/ci.yml/badge.svg)](https://github.com/llwwx/rulesync/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

---

## The Problem & Solution

Teams using multiple AI coding assistants end up copy-pasting the same architectural rules across half a dozen root files that inevitably drift apart.

```text
Before (6 hand-copied files drifting apart)      After (1 source, deterministic sync + CI check)
my-repo/                                         my-repo/
├── AGENTS.md                                    ├── .rulesync/
├── CLAUDE.md                                    │   └── rules.md          <-- Edit once here
├── GEMINI.md                                    ├── .rulesync.yaml        <-- Declare targets
├── .cursorrules                                 ├── AGENTS.md             (managed by rulesync)
├── .windsurfrules                               ├── CLAUDE.md             (managed by rulesync)
├── .cursor/rules/project.mdc                    ├── .cursor/rules/project.mdc
└── .github/copilot-instructions.md              └── .github/copilot-instructions.md
```

---

## Why `rulesync`?

- **Single runtime dependency & instant cold start**: Built strictly on Python's standard library (`argparse`) plus `PyYAML` (LibYAML C-accelerated when available). Zero network calls, no telemetry, no background daemon, millisecond CLI startup.
- **Anchored markers, full-path `lstat` guard & atomic writes**: Generated files carry a position-anchored `<!-- rulesync:managed:v1 | source: ... | sha256: ... | DO NOT EDIT -->` header. Every path component (`config`, `source`, `--from`, `output`) is verified via `os.lstat` to block path traversal, collisions, directories, and symlinks (even with `--force`). Pre-existing unmanaged files trigger an All-or-Nothing preflight abort, and disk writes use crash-atomic `os.replace` while preserving POSIX `umask` and existing file permissions.
- **Native Cursor `.mdc` frontmatter**: Keeps YAML frontmatter (`---`) strictly on line 1 so Cursor's parser works out of the box, serializes unset `globs` cleanly as `globs:` (never `globs: null`), and places the managed marker immediately after the closing `---`.
- **Cross-platform deterministic UTF-8 LF**: Strips UTF-8 BOMs, normalizes CRLF/CR to LF (`\n`), writes raw binary UTF-8 LF identically across Windows, macOS, and Linux, and short-circuits unchanged targets via byte-equality (`memcmp`) to preserve file `mtime`.
- **Property-tested invariants & CI / `pre-commit` ready**: Verified by Hypothesis property-based tests across 6 core invariants (BOM/LF normalization idempotency, marker bijectivity & position anchoring, arbitrary Unicode `.mdc` round-trips, workspace path closure, literal diff fidelity, and preflight atomicity).

---

## Supported Tools Matrix

All built-in targets allow overriding the output path via `targets.<name>.output` (validated to remain inside the project root and checked for collisions).

| Target | AI Tool / Ecosystem | Default Output Path | Format & Marker Placement |
| :--- | :--- | :--- | :--- |
| `agents` | OpenAI Codex / Amp / Universal `AGENTS.md` | `AGENTS.md` | Markdown + line-1 HTML managed header |
| `claude` | Anthropic Claude Code | `CLAUDE.md` | Markdown + line-1 HTML managed header |
| `gemini` | Google Gemini CLI / Code Assist | `GEMINI.md` | Markdown + line-1 HTML managed header |
| `copilot` | GitHub Copilot | `.github/copilot-instructions.md` | Markdown + line-1 HTML managed header |
| `cursor` | Cursor IDE (modern rules) | `.cursor/rules/project.mdc` | YAML frontmatter (`description`, `globs`, `alwaysApply`) + post-frontmatter header |
| `cursor-legacy` | Cursor IDE (legacy root rules) | `.cursorrules` | Markdown + line-1 HTML managed header |
| `windsurf` | Windsurf IDE | `.windsurfrules` | Markdown + line-1 HTML managed header |

---

## Quick Start

### 1. Install

```bash
# Isolated CLI install via uv or pipx (recommended)
uv tool install git+https://github.com/llwwx/rulesync.git
# or
pipx install git+https://github.com/llwwx/rulesync.git
```

*(Once published to PyPI: `uv tool install rulesync` / `pipx install rulesync` / `pip install rulesync`.)*

### 2. Initialize, Sync, and Verify in 30 Seconds

```bash
# Import existing rules from CLAUDE.md (or run `rulesync init` for a starter template)
rulesync init --from CLAUDE.md

# Adopt existing handwritten target files on first run (subsequent runs: `rulesync sync`)
rulesync sync --force

# Verify all enabled targets match the Single Source of Truth (with unified diff on drift)
rulesync check --diff
```

### Configuration (`.rulesync.yaml`)

```yaml
version: 1
source: .rulesync/rules.md

targets:
  agents: true          # -> AGENTS.md
  claude: true          # -> CLAUDE.md
  gemini: false         # -> GEMINI.md (disabled by default; can still run via -t gemini)
  copilot: true         # -> .github/copilot-instructions.md
  windsurf: false       # -> .windsurfrules
  cursor-legacy: false  # -> .cursorrules

  cursor:
    enabled: true
    output: .cursor/rules/project.mdc
    options:
      description: "Project coding standards and rules managed by rulesync"
      globs:
      always_apply: true
```

### CLI Reference

All commands accept `-c / --config <path>` (anchoring the workspace to that config file's parent directory) and `--no-color`.

| Command | Key Flags | Description |
| :--- | :--- | :--- |
| `rulesync init` | `--from <file>`, `--source <rel>`, `-f/--force` | Create `.rulesync.yaml` and `.rulesync/rules.md` (strips `.mdc` frontmatter and managed headers on import). |
| `rulesync sync` | `-t/--target <name>`, `-n/--dry-run`, `-f/--force` | Render and atomically sync enabled (or explicitly targeted) rule files in UTF-8 LF. |
| `rulesync check` | `-t/--target <name>`, `--diff` | Verify target files exist, carry a valid managed header, and match expected bytes. |
| `rulesync clean` | `-t/--target <name>`, `-n/--dry-run` | Delete only `rulesync`-managed files; unmanaged files and parent directories are kept untouched. |

### Exit Codes

| Code | Meaning |
| :---: | :--- |
| `0` | Success / all checked targets are in sync. |
| `1` | Drift detected, target file missing, unmanaged file conflict, or unsafe path (directory/symlink). |
| `2` | Configuration error (invalid YAML/schema, missing config or source file, unknown/undeclared `--target`, or path collision). |

---

## CI & `pre-commit` Integration

### GitHub Actions

```yaml
name: Verify AI Rules

on: [push, pull_request]

jobs:
  rulesync:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - run: pip install git+https://github.com/llwwx/rulesync.git
      - run: rulesync check --diff
```

### `pre-commit`

Add to `.pre-commit-config.yaml`:

```yaml
repos:
  - repo: https://github.com/llwwx/rulesync
    rev: v0.1.0
    hooks:
      - id: rulesync-check
```

---

## Adding a New Adapter in 1 Line

Targets are declared as immutable data-driven `TargetSpec` entries inside `ADAPTER_REGISTRY` in `src/rulesync/adapters.py`. Adding a new standard Markdown tool takes a single line:

```python
ADAPTER_REGISTRY: dict[str, TargetSpec] = {
    spec.name: spec
    for spec in (
        # ... existing targets ...
        TargetSpec("cline", ".clinerules", "Cline project rules (.clinerules)"),
    )
}
```

For tools requiring YAML frontmatter, pass `frontmatter=True` to `TargetSpec` (see `serialize_cursor_frontmatter` in `src/rulesync/adapters.py`).

---

## License

[MIT](LICENSE)
