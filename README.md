<div align="center">

<img src="assets/banner.svg" width="100%" alt="rulesync · The four default targets stop together when one managed file conflicts">

**Generate four coding-assistant instruction files from one Markdown source, inspect drift in CI and protect local edits before syncing.**

**English** · [简体中文](README.zh-CN.md) · [CI](https://github.com/llwwx/rulesync/actions/workflows/ci.yml) · [License](LICENSE)

[Why rulesync?](#why-rulesync) · [Quick start](#quick-start) · [Reading the result](#reading-the-result) · [Input, output and exit codes](#input-output-and-exit-codes) · [Release checks](#release-checks)

</div>

An editor may have a new rule that never reached the shared source. Inspect the diff first and use `--protect-edits` to pause regeneration when a managed file has changed locally.

## Quick start

**One minute with Python 3.10+ and Git** · Generate four instruction files from `.rulesync/rules.md`. Start in a fresh directory. PyYAML is the sole runtime dependency.

```bash
git clone https://github.com/llwwx/rulesync.git
python -m pip install ./rulesync
mkdir rulesync-demo
cd rulesync-demo
rulesync init
rulesync sync --protect-edits
rulesync check --diff
```

The default template writes `AGENTS.md`, `CLAUDE.md`, Copilot instructions and a Cursor rule. The check prints this summary.

```text
All 4 target(s) are in sync.
```

Edit `.rulesync/rules.md` for daily updates. **Plain `sync` can overwrite local changes to managed files.** With `--protect-edits`, a conflicting edit aborts the selected batch before any file is written. The check is a safeguard against accidental changes. A rewritten marker and matching body can pass it.

## Why rulesync?

One editor gets a new testing rule, another keeps stale instructions, and a manual change to `AGENTS.md` can vanish on regeneration. Keep shared rules in a reviewed file, render each adapter separately and compare the bytes before syncing.

<img src="assets/concept.svg" width="100%" alt="The four default targets stop together when one managed file conflicts">

The source changed and someone edited **AGENTS.md** directly. One conflict blocks every proposed write in this guarded sync. The three other files remain untouched pending review.

### Protect a teammate's edit

If someone appends `Local edit` to `AGENTS.md` while the source also changes, preview the refresh and inspect the diff.

```bash
rulesync sync --protect-edits --dry-run
rulesync check --diff
```

The preview returns `1`. A real guarded sync stops at the same preflight.

```text
Sync aborted: 1 conflict(s) detected. No files were modified.
```

| What changed | Guarded sync |
| --- | --- |
| Source body only, or a missing output | Refreshes unchanged generated bodies and creates missing files. |
| UTF-8 BOM or CRLF/CR only | Restores UTF-8 LF. Byte-identical files retain their timestamps. |
| Target body, marker, source path or document layout | Stops the selected batch. Check the diff and merge useful edits into the source. |
| Cursor frontmatter or target options | Stops for review. The marker records the source body, so an intentional option change and a manual frontmatter edit can look alike. |

After review, back up any local text you need. To regenerate just one managed file, run `rulesync sync -t agents` or `rulesync sync -t cursor` as appropriate. Then rerun the guarded sync and check. The option applies only to `sync`. Writes are atomic per file. Preflight cannot roll back an I/O failure midway through a batch.

### Adopt existing rule files

Choose your authoritative rules, for example `CLAUDE.md`. Import them first and preview changes:

```bash
rulesync init --from CLAUDE.md
rulesync sync --dry-run --force
```

> [!IMPORTANT]
> A normal `rulesync sync` aborts before writing when unmanaged targets conflict. Back up existing files, review the preview, and merge unique target-specific rules into the canonical source. Only then run `rulesync sync --force` explicitly to adopt the files. Routine syncs and `check --diff` need no `--force`.

---

<img src="assets/demo.svg" width="100%" alt="The clean check passes, a protected sync refuses all writes and the final check reports four issues">

[Inspect the terminal diff](assets/terminal-demo.svg). In a disposable project, append `New rule` to `.rulesync/rules.md` and `Local edit` to `AGENTS.md` before the guarded sync. Then run `rulesync check --diff` to decide which text to keep.

## Reading the result

The config directory defines the project root. Each adapter renders its own header and body. The checker reads existing files without rewriting them. The Python example starts in a fresh directory, so it cannot replace your current tool settings.

```python
from pathlib import Path
from tempfile import TemporaryDirectory

from rulesync.engine import run_check, run_init, run_sync

with TemporaryDirectory() as folder:
    config = Path(folder) / ".rulesync.yaml"
    run_init(config)
    run_sync(config, protect_edits=True)
    report = run_check(config)
    assert report.ok and len(report.items) == 4
    target = Path(folder) / "AGENTS.md"
    target.write_bytes(target.read_bytes() + b"Local edit\n")
    assert run_sync(config, protect_edits=True).blocked
    assert target.read_bytes().endswith(b"Local edit\n")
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
| `sync --protect-edits` | Verify the body against its own generation marker and compare the wrapper with current settings. Works with `--dry-run` and `-t`. Combining with `--force` exits `2`. |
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
- **Drift diagnostics** use complete output bytes and the marker's source digest. `rulesync check --diff` reports local changes even if the source digest also changed. Review Cursor options alongside the frontmatter.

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
| `rulesync sync` | `-t/--target <name>`, `-n/--dry-run`, `--protect-edits` or `-f/--force` | Render selected files and atomically replace each changed target in UTF-8 LF. |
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
| **Automated Test Suite** | The original benchmark covered **67** tests. Current tests also cover guarded sync, simultaneous edits, encoding repair and all seven adapters. |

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

<img src="assets/badges.svg" height="22" alt="rulesync 0.1.0 · Python · PyYAML · Ruff">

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
