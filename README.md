<div align="center">

# rulesync

**One Markdown source. Every AI coding agent. Zero rule drift.**

Deterministically generate and verify `CLAUDE.md`, `AGENTS.md`, Cursor `.mdc`, GitHub Copilot, Gemini, and Windsurf rule files from a Single Source of Truth.

[![CI](https://github.com/llwwx/rulesync/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/llwwx/rulesync/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/downloads/)
[![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-4c566a)](#supported-ai-tools)
[![Dependencies](https://img.shields.io/badge/dependencies-PyYAML%20only-009688)](#performance--engineering-rigor)
[![Tests](https://img.shields.io/badge/tests-67%20passed%20(Hypothesis)-2ea043)](#performance--engineering-rigor)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

**`English` \| [`简体中文`](README.zh-CN.md)**

[Why rulesync](#key-highlights) • [Supported Tools](#supported-ai-tools) • [Quick Start](#quick-start) • [Configuration](#configuration) • [CI & pre-commit](#ci--pre-commit-integration) • [Benchmarks & Rigor](#performance--engineering-rigor)

<br>

<img src="assets/terminal-demo.svg" width="800" alt="rulesync terminal demo">

</div>

---

## The Problem & Architecture

Teams adopting multiple AI coding tools end up maintaining five or six copies of the same project rules in the repository root. Within weeks, ad-hoc edits cause those files to contradict one another. `rulesync` compiles one canonical Markdown source into every agent's native format and enforces byte-level parity in CI.

```text
Before (6 hand-copied files drifting apart)      After (1 source, deterministic sync + CI guard)
my-repo/                                         my-repo/
├── AGENTS.md                                    ├── .rulesync/
├── CLAUDE.md                                    │   └── rules.md          <-- Edit once here (SSOT)
├── GEMINI.md                                    ├── .rulesync.yaml        <-- Declare targets
├── .cursorrules                                 ├── AGENTS.md             (managed by rulesync)
├── .windsurfrules                               ├── CLAUDE.md             (managed by rulesync)
├── .cursor/rules/project.mdc                    ├── .cursor/rules/project.mdc
└── .github/copilot-instructions.md              └── .github/copilot-instructions.md
```

```mermaid
flowchart LR
    SRC[".rulesync/rules.md (SSOT)"] --> ENG["rulesync (UTF-8 LF + SHA-256 Header + Atomic Write)"]
    CFG[".rulesync.yaml (Targets & Options)"] --> ENG
    ENG --> T1["AGENTS.md (Codex / Amp)"]
    ENG --> T2["CLAUDE.md (Claude Code)"]
    ENG --> T3[".cursor/rules/*.mdc (YAML Frontmatter)"]
    ENG --> T4[".github/copilot-instructions.md"]
    ENG --> T5["GEMINI.md / .windsurfrules / .cursorrules"]
    T1 --> CHK["rulesync check --diff (pre-commit & CI)"]
    T2 --> CHK
    T3 --> CHK
    T4 --> CHK
    T5 --> CHK
```

---

## Key Highlights

- **Single runtime dependency & instant cold start**: Built strictly on Python's standard library (`argparse`) plus `PyYAML` (LibYAML C-accelerated when available). Zero network calls, no telemetry, no daemon, millisecond CLI startup.
- **Position-anchored markers, All-or-Nothing preflight & `os.lstat` guard**: Every generated file carries a strictly anchored `<!-- rulesync:managed:v1 | source: ... | sha256: ... | DO NOT EDIT -->` header. Pre-existing unmanaged files abort the entire sync batch before touching disk unless `--force` is passed. Every path component (`config`, `source`, `--from`, `output`) is verified via `os.lstat` so directories and symlinks are never overwritten or followed, even with `--force`.
- **Native Cursor `.mdc` frontmatter**: Keeps YAML frontmatter (`---`) strictly on line 1 so Cursor's rule parser works natively, renders unset `globs` cleanly as `globs:` (never `globs: null`), escapes arbitrary Unicode/control scalars losslessly, and anchors the managed marker immediately after the closing `---`.
- **Deterministic UTF-8 LF & crash-atomic `os.replace`**: Strips UTF-8 BOMs, normalizes CRLF/CR to LF (`\n`), writes via sibling temp-file + `os.replace` (preserving POSIX `umask` and existing file modes), and short-circuits unchanged targets via byte-equality (`memcmp`) to preserve `mtime`.
- **Two-tier drift diagnostics**: `rulesync check --diff` compares full expected output bytes against disk while reading the embedded source `sha256` to pinpoint whether drift came from an unsynced source edit, an unauthorized edit to a generated file, a `.rulesync.yaml` option change, or CRLF/BOM conversion.

---

## Supported AI Tools

Every built-in target supports overriding its destination path via `targets.<name>.output` (validated to remain inside the project root and checked for collisions).

| Target | AI Tool / Ecosystem | Default Output Path | Format & Marker Placement |
| :--- | :--- | :--- | :--- |
| `agents` | OpenAI Codex / Amp / Universal `AGENTS.md` | `AGENTS.md` | Markdown + line-1 HTML managed header |
| `claude` | Anthropic Claude Code | `CLAUDE.md` | Markdown + line-1 HTML managed header |
| `gemini` | Google Gemini CLI / Code Assist | `GEMINI.md` | Markdown + line-1 HTML managed header |
| `copilot` | GitHub Copilot | `.github/copilot-instructions.md` | Markdown + line-1 HTML managed header |
| `cursor` | Cursor IDE (modern rules) | `.cursor/rules/project.mdc` | Line-1 YAML frontmatter (`description`, `globs`, `alwaysApply`) + post-frontmatter header |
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

# Local development / contributor setup
git clone https://github.com/llwwx/rulesync.git
cd rulesync
uv venv && uv pip install -e ".[dev]"
```

*(Once published to PyPI: `uv tool install rulesync` / `pipx install rulesync` / `pip install rulesync`.)*

### 2. Initialize, Sync, and Verify in 30 Seconds

```bash
# 1. Import existing rules from CLAUDE.md (or run `rulesync init` for a clean starter template)
rulesync init --from CLAUDE.md

# 2. Adopt existing handwritten target files on first run (subsequent runs: `rulesync sync`)
rulesync sync --force

# 3. Verify all enabled targets match the Single Source of Truth
rulesync check --diff
```

> [!IMPORTANT]
> **Why `--force` on the first sync?** If your repository already has handwritten `CLAUDE.md` or `AGENTS.md` files (without a `rulesync:managed:v1` marker), `rulesync sync` aborts the entire batch by default so manual rules are never overwritten accidentally. Pass `--force` **once** to adopt existing files; routine `rulesync sync` runs thereafter update managed files automatically while continuing to protect any unmanaged files, directories, and symlinks.

### Configuration

`.rulesync.yaml` supports concise boolean shorthand alongside full per-target mappings:

```yaml
version: 1
source: .rulesync/rules.md

targets:
  agents: true          # -> AGENTS.md
  claude: true          # -> CLAUDE.md
  gemini: false         # -> GEMINI.md (disabled by default; can still run via `-t gemini`)
  copilot: true         # -> .github/copilot-instructions.md
  windsurf: false       # -> .windsurfrules
  cursor-legacy: false  # -> .cursorrules

  cursor:
    enabled: true
    output: .cursor/rules/project.mdc
    options:
      description: "Project coding standards and rules managed by rulesync"
      globs:            # Omit or leave empty for `globs:`, or pass a string / list of strings
      always_apply: true
```

### CLI Reference

All commands accept `-c / --config <path>` (anchoring `project_root` to that config file's parent directory) and `--no-color` at either root or subcommand position.

| Command | Key Flags | Description |
| :--- | :--- | :--- |
| `rulesync init` | `--from <file>`, `--source <rel>`, `-f/--force` | Create `.rulesync.yaml` and `.rulesync/rules.md` (strips `.mdc` YAML frontmatter and managed headers on import). |
| `rulesync sync` | `-t/--target <name>`, `-n/--dry-run`, `-f/--force` | Render and atomically sync enabled (or explicitly `-t` targeted) rule files in binary UTF-8 LF. |
| `rulesync check` | `-t/--target <name>`, `--diff` | Verify target files exist, carry a valid anchored header, and match expected bytes. |
| `rulesync clean` | `-t/--target <name>`, `-n/--dry-run` | Remove only `rulesync`-managed files; unmanaged files and parent directories are kept intact. |

### Exit Codes

| Code | Meaning |
| :---: | :--- |
| `0` | Success / all checked targets are strictly in sync. |
| `1` | Content or line-ending drift, missing target file, unmanaged file conflict, or unsafe path (directory/symlink). |
| `2` | Configuration or CLI usage error (invalid YAML/schema, duplicate keys, missing config/source, unknown/undeclared `--target`, or path collision). |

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

## Performance & Engineering Rigor

`rulesync` is engineered to stay minimal, fast, and empirically verifiable (reproducible via `python scripts/bench.py` and `pytest -v`):

| Metric | Empirical Measurement (`v0.1.0`) |
| :--- | :--- |
| **Core Package Size** | **5** Python modules (`~930 SLOC`, 100% type-annotated, `~21 KB` wheel) |
| **Runtime Dependencies** | **1** (`PyYAML` only — zero `typer` / `rich` / `pydantic` import tree; `-61.8%` `sys.modules` on `check`) |
| **In-Memory Render Throughput** | **> 1,030,000 target renders/sec** (`~147,600` full 7-target suites/sec; custom single-line YAML frontmatter serializer) |
| **Steady-State Disk Verification** | `memcmp` byte-equality fast path after single-pass `os.lstat` with cached parent prefixes |
| **Automated Test Suite** | **67** unit, CLI E2E, and **Hypothesis** property-based tests (`200` generated examples per property) |

<details>
<summary><b>Formal Invariants Verified by Hypothesis (Click to expand)</b></summary>

<br>

| Invariant | Property Guarantee |
| :--- | :--- |
| **1. BOM & Line-Ending Idempotency** | Arbitrary mixes of UTF-8 BOM, `\r\n`, `\r`, `\n`, and trailing newlines normalize to identical pure-LF text and identical `SHA-256` digests (`N(N(s)) == N(s)`). |
| **2. Marker Bijectivity & Anchoring** | Source labels containing `\|`, `-->`, `%`, or Unicode whitespace round-trip losslessly; markers injected anywhere outside line 1 (or line 1 after frontmatter) never trigger false-positive ownership in `sync` or `clean`. |
| **3. Arbitrary Unicode `.mdc` Round-Trip** | Any valid UTF-8 `description` / `globs` (including `:`, quotes, `\n`, `---`, YAML keywords,Emoji, and control characters `\x00`–`\x1f`, `\x85`, `\u2028`, `\u2029`) serializes on a single line and deserializes under `yaml.safe_load` to the exact input dictionary. |
| **4. Workspace `os.lstat` Closure** | `config`, `source`, `--from`, and every `target.output` are lexically confined within `project_root`, pairwise collision-free, and verified component-by-component via `os.lstat` to block symlink/reparse-point escapes. |
| **5. Literal Unified Diff Fidelity** | `--diff` preserves leading unified-diff context spaces on `- item` Markdown lists and outputs bracket literals (`[bold]x[/bold]`, `[/]`, `[link](url)`, `\[TODO]`) verbatim. |
| **6. All-or-Nothing & Crash Atomicity** | Any conflict in a multi-target `sync` batch aborts preflight with zero bytes modified across the entire workspace; committed file writes use sibling temp-file + `os.replace`. |

</details>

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

Released under the [MIT License](LICENSE).
