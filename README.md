<div align="center">

<img src="assets/banner.svg" width="960" alt="rulesync · One rule source for four default targets">

**Generate tool-specific instruction files from one Markdown source and detect drift in CI.**

<img src="assets/badges.svg" height="22" alt="rulesync 0.1.0 · Python · PyYAML · Ruff">

**English** · [简体中文](README.zh-CN.md) · [CI](https://github.com/llwwx/rulesync/actions/workflows/ci.yml) · [License](LICENSE)

[Why rulesync?](#why-rulesync) · [Quick start](#quick-start) · [Reading the result](#reading-the-result) · [Input, output and exit codes](#input-output-and-exit-codes) · [Release checks](#release-checks)

</div>

## Why rulesync?

One editor gets a new testing rule, another keeps stale instructions, and a manual change to `AGENTS.md` vanishes on regeneration. Keep shared rules in a reviewed file, render each adapter separately and compare the bytes before syncing.

<p align="center">
  <img src="assets/concept.svg" width="960" alt="A local edit shows up even when the source is unchanged">
</p>

## Quick start

Requires Python 3.10+ and Git. Install this repository directly (PyYAML is the sole runtime dependency):

```bash
git clone https://github.com/llwwx/rulesync.git
cd rulesync
python -m pip install .
cd ..
```

Start in a fresh directory so your existing rules remain untouched:

```bash
mkdir rulesync-demo
cd rulesync-demo
rulesync init
rulesync sync
rulesync check --diff
```

Actual summary for the default template's four enabled targets:

```text
All 4 target(s) are in sync.
```

For daily edits, update `.rulesync/rules.md` once and run `rulesync sync`. If someone manually edits a generated file, `rulesync check --diff` exits 1 with the textual difference.

### Adopt existing rule files

Choose your authoritative rules, for example `CLAUDE.md`. Import them first and preview changes:

```bash
rulesync init --from CLAUDE.md
rulesync sync --dry-run --force
```

> [!IMPORTANT]
> A normal `rulesync sync` aborts before writing when unmanaged targets conflict. Back up existing files, review the preview, and merge unique target-specific rules into the canonical source. Only then run `rulesync sync --force` explicitly to adopt the files. Routine syncs and `check --diff` need no `--force`.

---

<p align="center">
  <img src="assets/demo.svg" width="960" alt="Default template · one edited target">
</p>

The second check runs after appending `Local edit` to the generated `AGENTS.md` in a disposable workspace. Run `rulesync check --diff` before deciding which text to keep.

## Reading the result

The config directory defines the project root. Each adapter renders its own header and body. The checker reads existing files without rewriting them. The Python example starts in a fresh directory, so it cannot replace your current tool settings.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from rulesync.engine import run_check, run_init, run_sync

with TemporaryDirectory() as folder:
    config = Path(folder) / ".rulesync.yaml"
    run_init(config)
    run_sync(config)
    report = run_check(config)
    assert report.ok and len(report.items) == 4
```

After installing the package, this command can gate a CI job.

```bash
rulesync check --diff
```

## Input, output and exit codes

| Item | Contract |
| --- | --- |
| `--config` | Choose a YAML config. Resolve target paths relative to its directory. |
| `sync --dry-run` | Preview changes. Review any conflict before overwriting an existing file. |
| `check --diff` | Compare expected and actual bytes, including line endings. No writes. |

`0` in sync · `1` target drift, conflict or missing output · `2` invalid configuration or usage.

Selected `CheckReport` properties expressed as JSON after the manual edit. The CLI prints text.

```json
{"ok": false, "issue_count": 1}
```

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
- **Deterministic UTF-8 LF & per-file atomic `os.replace`**: Strips UTF-8 BOMs, normalizes CRLF/CR to LF (`\n`), writes via sibling temp-file + `os.replace` (preserving POSIX `umask` and existing file modes), and short-circuits unchanged targets via byte-equality (`memcmp`) to preserve `mtime`.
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

permissions:
  contents: read

jobs:
  rulesync:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1
        with:
          persist-credentials: false
      - uses: actions/setup-python@6d4fd22b20465ccc0f7354476588e8df7c9ca0e0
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

The original v0.1.0 performance snapshot is retained below; results vary by Python installation and workload. Re-run `python scripts/bench.py` and `pytest -v` locally:

| Metric | Empirical Measurement (`v0.1.0`) |
| :--- | :--- |
| **Original benchmark package size** | **5** Python modules (`~930 SLOC`, 100% type-annotated, `~21 KB` wheel) |
| **Runtime Dependencies** | **1** (`PyYAML` only — zero `typer` / `rich` / `pydantic` import tree; `-61.8%` `sys.modules` on `check`) |
| **In-Memory Render Throughput** | **> 1,030,000 target renders/sec** (`~147,600` full 7-target suites/sec; custom single-line YAML frontmatter serializer) |
| **Steady-State Disk Verification** | `memcmp` byte-equality fast path after single-pass `os.lstat` with cached parent prefixes |
| **Automated Test Suite** | **67** unit, CLI E2E, and **Hypothesis** property-based tests in the original benchmark; 71 passed in the latest local regression audit |

<details>
<summary><b>Formal Invariants Verified by Hypothesis (Click to expand)</b></summary>

<br>

| Invariant | Property Guarantee |
| :--- | :--- |
| **1. BOM & Line-Ending Idempotency** | Arbitrary mixes of UTF-8 BOM, `\r\n`, `\r`, `\n`, and trailing newlines normalize to identical pure-LF text and identical `SHA-256` digests (`N(N(s)) == N(s)`). |
| **2. Marker Bijectivity & Anchoring** | Source labels containing `\|`, `-->`, `%`, or Unicode whitespace round-trip losslessly; markers injected anywhere outside line 1 (or line 1 after frontmatter) never trigger false-positive ownership in `sync` or `clean`. |
| **3. Arbitrary Unicode `.mdc` Round-Trip** | Any valid UTF-8 `description` / `globs` (including `:`, quotes, `\n`, `---`, YAML keywords,Emoji, and control characters `\x00`–`\x1f`, `\x85`, `\u2028`, `\u2029`) serializes on a single line and deserializes under `yaml.safe_load` to the exact input dictionary. |
| **4. Workspace `os.lstat` Closure** | `config`, `source`, `--from`, and every `target.output` are lexically confined within `project_root`, pairwise collision-free, and verified component-by-component via `os.lstat` to block symlink/reparse-point escapes. |
| **5. Literal Unified Diff Fidelity** | `--diff` preserves leading unified-diff context spaces on `- item` Markdown lists and outputs bracket literals (`[bold]x[/bold]`, `[/]`, `[link](README.md)`, `\[TODO]`) verbatim. |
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

## Troubleshooting, scope & contributing

- **UNMANAGED / CONFLICT:** use the dry-run adoption procedure above. Never force writes simply to silence the checker.
- **DRIFT:** edit the canonical source, then sync. Run `rulesync check --diff` to distinguish generated-file drift from configuration or source changes.
- **Invalid YAML or path:** inspect duplicate keys, overlapping output paths and non-regular files. The config directory is always the project root.
- **What this verifies:** deterministic byte parity and declared file placement; it does not interpret rule meaning, enforce agent behavior, or guarantee transaction-wide atomicity during I/O failure. Managed hashes identify content, not a cryptographic signature.

For contributions:

```bash
python -m pip install -e ".[dev]"
python -m pytest -v
rulesync check --diff
python scripts/bench.py
```

Follow [the repository rules](AGENTS.md) and provide a minimal reproducible configuration for regressions.

## Release checks

Run from a fresh checkout in an isolated environment. See the [workflow](.github/workflows/ci.yml) for the full platform matrix.

```bash
python -m pip install ".[dev]" build "ruff==0.17.8"
ruff check .
ruff format --check .
python -m pytest -v
python -m build
python tools/check_release.py dist
```

## License

Released under the [MIT License](LICENSE).
