"""Core engine for init, sync, check, and clean with lstat caching and byte-equality fast paths."""

from __future__ import annotations

import os
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Generic, TypeVar

from rulesync import ConfigError, ConflictError
from rulesync.adapters import (
    ADAPTER_REGISTRY,
    CanonicalRuleSet,
    TargetConfig,
    TargetSpec,
    decode_utf8_bytes,
    extract_imported_body,
    get_adapter,
    list_adapter_names,
    normalize_text,
    sha256_text,
    try_decode_utf8,
)
from rulesync.config import WorkspaceConfig, is_symlink_stat, load_config, resolve_within_root

DEFAULT_SOURCE_REL = ".rulesync/rules.md"
DEFAULT_RULES_TEMPLATE = """\
# Project Coding Rules

## Core Principles
- Keep changes minimal, focused, and easy to review.
- Follow existing architecture, naming conventions, and module boundaries.
- Prefer explicit types and clear error handling over implicit magic.

## Testing & Verification
- Add or update automated tests for every behavioral change or bug fix.
- Run the test suite locally before considering a task complete.
"""


class SyncStatus(str, Enum):
    CREATED = "CREATED"
    UPDATED = "UPDATED"
    OVERWRITTEN = "OVERWRITTEN"
    UNCHANGED = "UNCHANGED"
    WOULD_CREATE = "WOULD CREATE"
    WOULD_UPDATE = "WOULD UPDATE"
    WOULD_OVERWRITE = "WOULD OVERWRITE"
    CONFLICT = "CONFLICT"


class CheckStatus(str, Enum):
    OK = "OK"
    MISSING = "MISSING"
    DRIFT = "DRIFT"
    UNMANAGED = "UNMANAGED"
    CONFLICT = "CONFLICT"


class CleanStatus(str, Enum):
    REMOVED = "REMOVED"
    WOULD_REMOVE = "WOULD REMOVE"
    SKIPPED = "SKIPPED"
    ABSENT = "ABSENT"


_StatusT = TypeVar("_StatusT", SyncStatus, CheckStatus, CleanStatus)


@dataclass(frozen=True, slots=True)
class TargetItem(Generic[_StatusT]):
    target: str
    rel_path: str
    status: _StatusT
    detail: str = ""
    diff: str = ""

    @property
    def reason(self) -> str:
        return self.detail


@dataclass(frozen=True, slots=True)
class InitReport:
    project_root: Path
    actions: tuple[tuple[str, str], ...]
    imported_from: str | None = None


@dataclass(frozen=True, slots=True)
class SyncReport:
    items: tuple[TargetItem[SyncStatus], ...]
    dry_run: bool
    blocked: bool


@dataclass(frozen=True, slots=True)
class CheckReport:
    items: tuple[TargetItem[CheckStatus], ...]

    @property
    def ok(self) -> bool:
        return all(item.status == CheckStatus.OK for item in self.items)

    @property
    def issue_count(self) -> int:
        return sum(1 for item in self.items if item.status != CheckStatus.OK)


@dataclass(frozen=True, slots=True)
class CleanReport:
    items: tuple[TargetItem[CleanStatus], ...]
    dry_run: bool


_DRY_STATUS_MAP = {
    SyncStatus.CREATED: SyncStatus.WOULD_CREATE,
    SyncStatus.UPDATED: SyncStatus.WOULD_UPDATE,
    SyncStatus.OVERWRITTEN: SyncStatus.WOULD_OVERWRITE,
    SyncStatus.UNCHANGED: SyncStatus.UNCHANGED,
    SyncStatus.CONFLICT: SyncStatus.CONFLICT,
}


def _default_config_yaml(source_rel_posix: str) -> str:
    from json import dumps

    return (
        f"# rulesync configuration\nversion: 1\nsource: {dumps(source_rel_posix, ensure_ascii=False)}\n\ntargets:\n"
        "  agents: true\n  claude: true\n  gemini: false\n  copilot: true\n  windsurf: false\n  cursor-legacy: false\n"
        "  cursor:\n    enabled: true\n    output: .cursor/rules/project.mdc\n    options:\n"
        '      description: "Project coding standards and rules managed by rulesync"\n      globs:\n      always_apply: true\n'
    )


def write_utf8_lf(path: Path, content: str) -> None:
    import tempfile

    if "\r" in content:
        content = content.replace("\r\n", "\n").replace("\r", "\n")
    data = content.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        target_mode = os.lstat(path).st_mode & 0o777
    except FileNotFoundError:
        cur_umask = os.umask(0o022)
        os.umask(cur_umask)
        target_mode = 0o666 & ~cur_umask

    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".rulesync-tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp_name, target_mode)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
        raise


def _read_file_bytes(path_str: str) -> bytes:
    with open(path_str, "rb") as fh:
        return fh.read()


def _inspect_path(project_root: Path, rel_posix: str, safe_dirs: set[str]) -> tuple[str, str | None]:
    root_str = str(project_root)
    parts = rel_posix.split("/")
    prefix = ""
    for idx, part in enumerate(parts):
        prefix = f"{prefix}/{part}" if prefix else part
        is_last = idx == len(parts) - 1
        if not is_last and prefix in safe_dirs:
            continue
        cur_str = os.path.join(root_str, prefix.replace("/", os.sep))
        try:
            st = os.lstat(cur_str)
        except FileNotFoundError:
            return "MISSING", None
        if is_symlink_stat(cur_str, st):
            return "UNSAFE", (
                "target path is a symbolic link" if is_last else f"parent path '{prefix}' is a symbolic link"
            )
        if is_last:
            if stat.S_ISDIR(st.st_mode):
                return "UNSAFE", "target path is a directory"
            return (
                ("FILE", None)
                if stat.S_ISREG(st.st_mode)
                else ("UNSAFE", "target path is not a regular file")
            )
        if not stat.S_ISDIR(st.st_mode):
            return "UNSAFE", f"parent path '{prefix}' is an existing non-directory file"
        safe_dirs.add(prefix)
    return "MISSING", None


def select_targets(
    cfg: WorkspaceConfig,
    requested: Sequence[str] | None = None,
    *,
    include_disabled_by_default: bool = False,
) -> list[TargetConfig]:
    if not requested:
        return (
            list(cfg.targets.values())
            if include_disabled_by_default
            else [t for t in cfg.targets.values() if t.enabled]
        )

    names: list[str] = []
    for raw in requested:
        tokens = [tok.strip() for tok in raw.split(",")]
        if any(not tok for tok in tokens):
            raise ConfigError("Target name passed to '--target / -t' cannot be empty.")
        for tok in tokens:
            if tok not in names:
                names.append(tok)

    selected: list[TargetConfig] = []
    for name in names:
        if name not in ADAPTER_REGISTRY:
            raise ConfigError(
                f"Unknown target '{name}'. Available adapters: {', '.join(list_adapter_names())}."
            )
        if name not in cfg.targets:
            raise ConfigError(f"Target '{name}' is not declared under 'targets' in '{cfg.config_path.name}'.")
        selected.append(cfg.targets[name])
    return selected


def load_canonical_ruleset(cfg: WorkspaceConfig, *, safe_dirs: set[str] | None = None) -> CanonicalRuleSet:
    kind, reason = _inspect_path(
        cfg.project_root, cfg.source_rel_posix, safe_dirs if safe_dirs is not None else set()
    )
    if kind == "UNSAFE":
        raise ConfigError(f"Unsafe source path '{cfg.source_rel_posix}': {reason}.")
    if kind == "MISSING":
        raise ConfigError(
            f"Source rules file not found: '{cfg.source_rel_posix}' (resolved: '{cfg.source_path}')."
        )
    body = normalize_text(decode_utf8_bytes(_read_file_bytes(str(cfg.source_path)), cfg.source_rel_posix))
    return CanonicalRuleSet((cfg.source_rel_posix,), body, sha256_text(body))


def run_init(
    config_path: Path,
    *,
    source_rel: str = DEFAULT_SOURCE_REL,
    from_path: Path | None = None,
    force: bool = False,
) -> InitReport:
    lexical_cfg = Path(os.path.abspath(config_path))
    try:
        cfg_st: os.stat_result | None = os.lstat(lexical_cfg)
    except FileNotFoundError:
        cfg_st = None

    if cfg_st is not None:
        if is_symlink_stat(lexical_cfg, cfg_st):
            raise ConflictError(
                f"Configuration path '{config_path}' is a symbolic link; refusing to overwrite."
            )
        if stat.S_ISDIR(cfg_st.st_mode):
            raise ConflictError(f"Configuration path '{config_path}' is a directory; refusing to overwrite.")
        if not stat.S_ISREG(cfg_st.st_mode):
            raise ConflictError(
                f"Configuration path '{config_path}' is not a regular file; refusing to overwrite."
            )
    if not lexical_cfg.parent.exists():
        raise ConfigError(f"Parent directory does not exist: '{lexical_cfg.parent}'.")

    project_root = lexical_cfg.parent.resolve()
    resolved_cfg = project_root / lexical_cfg.name
    source_path, source_rel_posix = resolve_within_root(project_root, source_rel, "--source")
    if os.path.normcase(str(source_path)) == os.path.normcase(str(resolved_cfg)):
        raise ConfigError(
            f"Source rules path '{source_rel_posix}' cannot be the same as '{resolved_cfg.name}'."
        )

    safe_dirs: set[str] = set()
    src_kind, src_reason = _inspect_path(project_root, source_rel_posix, safe_dirs)
    if src_kind == "UNSAFE":
        raise ConflictError(f"Source path '{source_rel_posix}' cannot be initialized: {src_reason}.")

    imported_label: str | None = None
    if from_path is not None:
        if from_path.is_absolute():
            imp_file = Path(os.path.abspath(from_path))
            if imp_file == project_root or not imp_file.is_relative_to(project_root):
                raise ConfigError(f"Import path '{from_path}' escapes project root '{project_root}'.")
            imported_label = imp_file.relative_to(project_root).as_posix()
        else:
            imp_file, imported_label = resolve_within_root(project_root, str(from_path), "--from")
        imp_kind, imp_reason = _inspect_path(project_root, imported_label, safe_dirs)
        if imp_kind == "UNSAFE":
            raise ConfigError(f"Unsafe import path '{imported_label}': {imp_reason}.")
        if imp_kind == "MISSING":
            raise ConfigError(f"Import file not found: '{from_path}'.")
        raw_text = decode_utf8_bytes(imp_file.read_bytes(), imported_label)
        source_body = extract_imported_body(raw_text, strip_frontmatter=imp_file.suffix.lower() == ".mdc")
    else:
        source_body = normalize_text(DEFAULT_RULES_TEMPLATE)

    cfg_exists, src_exists = cfg_st is not None, src_kind == "FILE"
    if not force and (cfg_exists or src_exists):
        existing = [n for ok, n in ((cfg_exists, resolved_cfg.name), (src_exists, source_rel_posix)) if ok]
        raise ConflictError(f"File(s) already exist: {', '.join(existing)}. Use '--force' to overwrite.")

    write_utf8_lf(source_path, source_body)
    write_utf8_lf(resolved_cfg, _default_config_yaml(source_rel_posix))
    actions = (
        ("OVERWRITTEN" if src_exists else "CREATED", source_rel_posix),
        ("OVERWRITTEN" if cfg_exists else "CREATED", resolved_cfg.name),
    )
    return InitReport(project_root, actions, imported_label)


def _target_loc(project_root: Path, tcfg: TargetConfig) -> tuple[Path, str]:
    if tcfg.resolved_output is not None:
        return tcfg.resolved_output, tcfg.output_rel_posix
    return resolve_within_root(
        project_root, get_adapter(tcfg.name).effective_output_rel(tcfg), f"targets.{tcfg.name}.output"
    )


def _plan_existing_target(
    actual: bytes,
    rendered: str,
    rel_posix: str,
    spec: TargetSpec,
    ruleset: CanonicalRuleSet,
    tcfg: TargetConfig,
    *,
    force: bool,
    protect_edits: bool,
) -> tuple[SyncStatus, str]:
    if actual == rendered.encode("utf-8"):
        return SyncStatus.UNCHANGED, ""
    decoded = try_decode_utf8(actual)
    header = spec.parse_managed_header(decoded) if decoded is not None else None
    if decoded is None or header is None:
        if force:
            return SyncStatus.OVERWRITTEN, "adopted unmanaged file (--force)"
        return SyncStatus.CONFLICT, (
            "unmanaged file exists. Review before adopting with 'rulesync sync --force' "
            f"or importing with 'rulesync init --from {rel_posix}'"
        )
    if protect_edits:
        reason = spec.managed_edit_reason(decoded, header, ruleset, tcfg)
        if reason:
            return SyncStatus.CONFLICT, f"{reason}. Review with 'rulesync check --diff' before syncing"
    return SyncStatus.UPDATED, ""


def run_sync(
    config_path: Path,
    *,
    requested_targets: Sequence[str] | None = None,
    dry_run: bool = False,
    force: bool = False,
    protect_edits: bool = False,
) -> SyncReport:
    """Preflight all selected targets before applying any writes.

    With protect_edits, a managed file must still match its own generation
    marker and the configured adapter layout before a source refresh.
    """
    if protect_edits and force:
        raise ConfigError("'--protect-edits' and '--force' cannot be combined.")
    cfg = load_config(config_path)
    safe_dirs: set[str] = set()
    ruleset = load_canonical_ruleset(cfg, safe_dirs=safe_dirs)
    plans: list[tuple[str, str, Path, str, SyncStatus, str]] = []
    has_conflict = False

    for tcfg in select_targets(cfg, requested_targets):
        spec = get_adapter(tcfg.name)
        out_path, rel_posix = _target_loc(cfg.project_root, tcfg)
        rendered = spec.render(ruleset, tcfg)
        kind, reason = _inspect_path(cfg.project_root, rel_posix, safe_dirs)

        if kind == "UNSAFE":
            has_conflict = True
            plans.append(
                (
                    tcfg.name,
                    rel_posix,
                    out_path,
                    rendered,
                    SyncStatus.CONFLICT,
                    f"{reason}; refusing to overwrite",
                )
            )
        elif kind == "MISSING":
            plans.append((tcfg.name, rel_posix, out_path, rendered, SyncStatus.CREATED, ""))
        else:
            status, detail = _plan_existing_target(
                _read_file_bytes(str(out_path)),
                rendered,
                rel_posix,
                spec,
                ruleset,
                tcfg,
                force=force,
                protect_edits=protect_edits,
            )
            has_conflict |= status == SyncStatus.CONFLICT
            plans.append((tcfg.name, rel_posix, out_path, rendered, status, detail))

    if has_conflict:
        items = tuple(
            TargetItem(
                n,
                r,
                SyncStatus.CONFLICT if st == SyncStatus.CONFLICT else _DRY_STATUS_MAP[st],
                d if st == SyncStatus.CONFLICT else "aborted due to conflict in another target",
            )
            for n, r, _, _, st, d in plans
        )
        return SyncReport(items, dry_run, blocked=True)
    if dry_run:
        return SyncReport(
            tuple(TargetItem(n, r, _DRY_STATUS_MAP[st], d) for n, r, _, _, st, d in plans), True, False
        )

    applied: list[TargetItem[SyncStatus]] = []
    for n, r, out_path, rendered, st, d in plans:
        if st in (SyncStatus.CREATED, SyncStatus.UPDATED, SyncStatus.OVERWRITTEN):
            write_utf8_lf(out_path, rendered)
        applied.append(TargetItem(n, r, st, d))
    return SyncReport(tuple(applied), False, False)


def _split_lf_lines(text: str) -> list[str]:
    lf = text.replace("\r\n", "\n").replace("\r", "\n").removesuffix("\n")
    return [line.rstrip("\r\n") for line in lf.split("\n")] if lf else []


def _format_drift_diff(rel_posix: str, expected_bytes: bytes, actual_bytes: bytes) -> str:
    import difflib

    expected_text, actual_text = expected_bytes.decode("utf-8"), actual_bytes.decode("utf-8-sig")
    stripped = actual_bytes.removeprefix(b"\xef\xbb\xbf")
    if stripped.replace(b"\r\n", b"\n").replace(b"\r", b"\n") == expected_bytes:
        notes = [
            lbl
            for cond, lbl in (
                (actual_bytes.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM present"),
                (b"\r" in actual_bytes, "CRLF/CR line endings present"),
            )
            if cond
        ]
        return f"--- expected/{rel_posix} (UTF-8 LF)\n+++ actual/{rel_posix} ({', '.join(notes)})"

    diff_lines = [
        line.rstrip("\r\n")
        for line in difflib.unified_diff(
            _split_lf_lines(expected_text),
            _split_lf_lines(actual_text),
            fromfile=f"expected/{rel_posix}",
            tofile=f"actual/{rel_posix}",
            lineterm="",
        )
    ]
    actual_lf = actual_text.replace("\r\n", "\n").replace("\r", "\n")
    if not diff_lines and expected_text.endswith("\n") != actual_lf.endswith("\n"):
        return f"--- expected/{rel_posix}\n+++ actual/{rel_posix}\n\\ No newline at end of file"
    return "\n".join(diff_lines)


def run_check(
    config_path: Path, *, requested_targets: Sequence[str] | None = None, include_diff: bool = False
) -> CheckReport:
    cfg = load_config(config_path)
    safe_dirs: set[str] = set()
    ruleset = load_canonical_ruleset(cfg, safe_dirs=safe_dirs)
    results: list[TargetItem[CheckStatus]] = []

    for tcfg in select_targets(cfg, requested_targets):
        spec = get_adapter(tcfg.name)
        out_path, rel_posix = _target_loc(cfg.project_root, tcfg)
        kind, reason = _inspect_path(cfg.project_root, rel_posix, safe_dirs)

        if kind == "UNSAFE":
            results.append(TargetItem(tcfg.name, rel_posix, CheckStatus.CONFLICT, str(reason)))
            continue
        if kind == "MISSING":
            results.append(
                TargetItem(
                    tcfg.name,
                    rel_posix,
                    CheckStatus.MISSING,
                    "target file does not exist; run 'rulesync sync'",
                )
            )
            continue

        expected_bytes = spec.render(ruleset, tcfg).encode("utf-8")
        actual_bytes = _read_file_bytes(str(out_path))
        if actual_bytes == expected_bytes:
            results.append(TargetItem(tcfg.name, rel_posix, CheckStatus.OK))
            continue

        decoded = try_decode_utf8(actual_bytes)
        header = spec.parse_managed_header(decoded) if decoded is not None else None
        if decoded is None:
            results.append(
                TargetItem(
                    tcfg.name, rel_posix, CheckStatus.UNMANAGED, "non-UTF-8 file without managed header"
                )
            )
            continue
        if header is None:
            results.append(
                TargetItem(
                    tcfg.name,
                    rel_posix,
                    CheckStatus.UNMANAGED,
                    "handwritten file exists; use 'rulesync sync --force' to adopt",
                )
            )
            continue

        if (
            actual_bytes.removeprefix(b"\xef\xbb\xbf").replace(b"\r\n", b"\n").replace(b"\r", b"\n")
            == expected_bytes
        ):
            msg = "CRLF line endings or UTF-8 BOM detected (expected pure UTF-8 LF)"
        elif edit := spec.managed_edit_reason(decoded, header, ruleset, tcfg):
            source_note = (
                ". Source digest also differs" if header.source_sha256 != ruleset.source_sha256 else ""
            )
            msg = f"{edit}{source_note}. Review the diff before syncing"
        elif header.source_sha256 != ruleset.source_sha256:
            msg = "source updated; run 'rulesync sync'"
        else:
            msg = "target modified locally or target config changed; run 'rulesync sync'"
        diff_txt = _format_drift_diff(rel_posix, expected_bytes, actual_bytes) if include_diff else ""
        results.append(TargetItem(tcfg.name, rel_posix, CheckStatus.DRIFT, msg, diff_txt))

    return CheckReport(tuple(results))


def run_clean(
    config_path: Path, *, requested_targets: Sequence[str] | None = None, dry_run: bool = False
) -> CleanReport:
    cfg = load_config(config_path)
    safe_dirs: set[str] = set()
    results: list[TargetItem[CleanStatus]] = []

    for tcfg in select_targets(cfg, requested_targets, include_disabled_by_default=True):
        spec = get_adapter(tcfg.name)
        out_path, rel_posix = _target_loc(cfg.project_root, tcfg)
        kind, reason = _inspect_path(cfg.project_root, rel_posix, safe_dirs)

        if kind == "UNSAFE":
            results.append(TargetItem(tcfg.name, rel_posix, CleanStatus.SKIPPED, f"{reason}; kept safe"))
        elif kind == "MISSING":
            results.append(TargetItem(tcfg.name, rel_posix, CleanStatus.ABSENT))
        else:
            decoded = try_decode_utf8(out_path.read_bytes())
            if decoded is None or spec.parse_managed_header(decoded) is None:
                results.append(
                    TargetItem(tcfg.name, rel_posix, CleanStatus.SKIPPED, "unmanaged file; kept safe")
                )
            elif dry_run:
                results.append(TargetItem(tcfg.name, rel_posix, CleanStatus.WOULD_REMOVE))
            else:
                out_path.unlink()
                results.append(TargetItem(tcfg.name, rel_posix, CleanStatus.REMOVED))
    return CleanReport(tuple(results), dry_run)
