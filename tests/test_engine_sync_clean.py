"""Tests for sync and clean engines, conflict preflight, symlink/dir guards, and -t semantics."""

from __future__ import annotations

from pathlib import Path
import os
import stat
import time

import pytest

from rulesync import ConfigError
from rulesync.adapters import format_managed_header
from rulesync.engine import (
    CheckStatus,
    CleanStatus,
    SyncStatus,
    run_check,
    run_clean,
    run_init,
    run_sync,
    write_utf8_lf,
)
from tests.helpers import assert_pure_utf8_lf, try_create_symlink


def test_tc_sync_01_and_02_create_utf8_lf_and_idempotent_mtime(tmp_project: Path) -> None:
    """TC-SYNC-01 & TC-SYNC-02: First sync writes pure UTF-8 LF; repeat sync preserves mtime."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)

    first = run_sync(cfg_path)
    assert not first.blocked
    assert all(item.status == SyncStatus.CREATED for item in first.items)

    expected_paths = [
        tmp_project / "AGENTS.md",
        tmp_project / "CLAUDE.md",
        tmp_project / ".github" / "copilot-instructions.md",
        tmp_project / ".cursor" / "rules" / "project.mdc",
    ]
    mtimes_before: dict[Path, int] = {}
    for p in expected_paths:
        assert_pure_utf8_lf(p)
        mtimes_before[p] = p.stat().st_mtime_ns

    time.sleep(0.02)
    second = run_sync(cfg_path)
    assert not second.blocked
    assert all(item.status == SyncStatus.UNCHANGED for item in second.items)
    for p in expected_paths:
        assert p.stat().st_mtime_ns == mtimes_before[p]


def test_tc_sync_03_and_04_all_or_nothing_conflict_preflight_and_force(
    tmp_project: Path,
) -> None:
    """TC-SYNC-03 & TC-SYNC-04: Unmanaged target aborts entire sync batch; --force adopts it."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)

    handwritten_agents = tmp_project / "AGENTS.md"
    handwritten_text = "# Handwritten Agents Guide\nDo not lose me accidentally.\n"
    handwritten_agents.write_bytes(handwritten_text.encode("utf-8"))

    blocked_report = run_sync(cfg_path, force=False)
    assert blocked_report.blocked is True
    assert handwritten_agents.read_text(encoding="utf-8") == handwritten_text
    # All-or-nothing: other targets in the same batch must NOT have been written
    assert not (tmp_project / "CLAUDE.md").exists()
    assert not (tmp_project / ".cursor" / "rules" / "project.mdc").exists()

    forced_report = run_sync(cfg_path, force=True)
    assert forced_report.blocked is False
    status_by_target = {i.target: i.status for i in forced_report.items}
    assert status_by_target["agents"] == SyncStatus.OVERWRITTEN
    assert status_by_target["claude"] == SyncStatus.CREATED
    assert "rulesync:managed:v1" in assert_pure_utf8_lf(handwritten_agents)
    assert_pure_utf8_lf(tmp_project / "CLAUDE.md")


def test_tc_sync_05_dry_run_writes_nothing(tmp_project: Path) -> None:
    """TC-SYNC-05: --dry-run inspects targets without creating files or directories."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)

    report = run_sync(cfg_path, dry_run=True)
    assert report.dry_run is True
    assert report.blocked is False
    assert all(item.status == SyncStatus.WOULD_CREATE for item in report.items)
    assert not (tmp_project / "CLAUDE.md").exists()
    assert not (tmp_project / ".cursor").exists()


def test_tc_sync_06_and_rev5_unified_target_flag_semantics(tmp_project: Path) -> None:
    """TC-SYNC-06 & Revision 5: -t runs declared disabled targets; rejects undeclared or unknown."""
    cfg_path = tmp_project / ".rulesync.yaml"
    (tmp_project / ".rulesync").mkdir()
    (tmp_project / ".rulesync" / "rules.md").write_bytes(b"# Rules\n")
    # Declare claude (enabled) and gemini (disabled); omit windsurf completely
    cfg_path.write_bytes(
        b"version: 1\n"
        b"source: .rulesync/rules.md\n"
        b"targets:\n"
        b"  claude: true\n"
        b"  gemini: false\n"
    )

    # Explicit -t gemini must execute even though enabled: false
    sync_rep = run_sync(cfg_path, requested_targets=["gemini"])
    assert not sync_rep.blocked
    assert [i.target for i in sync_rep.items] == ["gemini"]
    assert_pure_utf8_lf(tmp_project / "GEMINI.md")
    assert not (tmp_project / "CLAUDE.md").exists()

    chk_rep = run_check(cfg_path, requested_targets=["gemini"])
    assert chk_rep.ok
    assert [i.target for i in chk_rep.items] == ["gemini"]

    cln_rep = run_clean(cfg_path, requested_targets=["gemini"])
    assert [i.status for i in cln_rep.items] == [CleanStatus.REMOVED]
    assert not (tmp_project / "GEMINI.md").exists()

    # Registered adapter NOT declared in .rulesync.yaml -> ConfigError across sync/check/clean
    for fn in (run_sync, run_check, run_clean):
        with pytest.raises(ConfigError, match="not declared under 'targets'"):
            fn(cfg_path, requested_targets=["windsurf"])

    # Completely unknown adapter -> ConfigError across sync/check/clean
    for fn in (run_sync, run_check, run_clean):
        with pytest.raises(ConfigError, match="Unknown target 'nonexistent'"):
            fn(cfg_path, requested_targets=["nonexistent"])


def test_tc_cln_01_and_02_and_rev4_clean_preserves_unmanaged_and_parent_dirs(
    tmp_project: Path,
) -> None:
    """TC-CLN-01, TC-CLN-02 & Revision 4: clean deletes only managed files and keeps parent dirs."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)
    run_sync(cfg_path)

    # Replace AGENTS.md with an unmanaged handwritten file
    agents_file = tmp_project / "AGENTS.md"
    agents_file.write_bytes(b"# Handwritten AGENTS\n")

    # Create GEMINI.md with a fake marker buried inside body paragraphs (must NOT be deleted!)
    fake_marker = format_managed_header(".rulesync/rules.md", "e" * 64)
    gemini_file = tmp_project / "GEMINI.md"
    gemini_file.write_bytes(
        f"# Handwritten Gemini Doc\n\nExample marker:\n{fake_marker}\n".encode("utf-8")
    )

    # Dry-run deletes nothing
    dry = run_clean(cfg_path, dry_run=True)
    assert dry.dry_run is True
    assert (tmp_project / "CLAUDE.md").exists()

    # Real clean
    report = run_clean(cfg_path, dry_run=False)
    by_target = {i.target: i.status for i in report.items}
    assert by_target["claude"] == CleanStatus.REMOVED
    assert by_target["copilot"] == CleanStatus.REMOVED
    assert by_target["cursor"] == CleanStatus.REMOVED
    assert by_target["agents"] == CleanStatus.SKIPPED
    assert by_target["gemini"] == CleanStatus.SKIPPED

    assert not (tmp_project / "CLAUDE.md").exists()
    assert agents_file.exists()
    assert gemini_file.exists()

    # Revision 4: parent directories .github/ and .cursor/rules/ must NOT be deleted
    assert (tmp_project / ".github").is_dir()
    assert (tmp_project / ".cursor" / "rules").is_dir()

    # Repeat clean is idempotent
    second = run_clean(cfg_path)
    by_target_second = {i.target: i.status for i in second.items}
    assert by_target_second["claude"] == CleanStatus.ABSENT


def test_rev4_directory_at_target_path_protected_even_with_force(tmp_project: Path) -> None:
    """Revision 4: Directory at target path blocks sync (even --force), fails check, skipped by clean."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)

    dir_at_claude = tmp_project / "CLAUDE.md"
    dir_at_claude.mkdir()
    keep_inside = dir_at_claude / "nested.txt"
    keep_inside.write_bytes(b"precious\n")

    sync_rep = run_sync(cfg_path, force=True)
    assert sync_rep.blocked is True
    claude_sync = next(i for i in sync_rep.items if i.target == "claude")
    assert claude_sync.status == SyncStatus.CONFLICT
    assert "directory" in claude_sync.detail
    assert keep_inside.exists()

    chk_rep = run_check(cfg_path)
    assert not chk_rep.ok
    claude_chk = next(i for i in chk_rep.items if i.target == "claude")
    assert claude_chk.status == CheckStatus.CONFLICT
    assert "directory" in claude_chk.reason

    cln_rep = run_clean(cfg_path)
    claude_cln = next(i for i in cln_rep.items if i.target == "claude")
    assert claude_cln.status == CleanStatus.SKIPPED
    assert dir_at_claude.is_dir()
    assert keep_inside.exists()


def test_rev4_symlink_at_target_path_protected_even_with_force(
    tmp_path: Path, tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revision 4: Symlink at target path blocks sync (even --force), fails check, skipped by clean."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)

    outside_secret = tmp_path / "outside_secret.txt"
    outside_secret.write_bytes(b"DO NOT TOUCH EXTERNAL FILE\n")

    claude_target = tmp_project / "CLAUDE.md"
    real_symlink = try_create_symlink(claude_target, outside_secret)
    if not real_symlink:
        # Fallback on unprivileged Windows hosts without SeCreateSymbolicLinkPrivilege
        claude_target.write_bytes(b"placeholder\n")
        orig_is_symlink = Path.is_symlink

        def _fake_is_symlink(self: Path) -> bool:
            if self.name == "CLAUDE.md" and self.parent == tmp_project.resolve():
                return True
            return orig_is_symlink(self)

        monkeypatch.setattr(Path, "is_symlink", _fake_is_symlink)

    sync_rep = run_sync(cfg_path, force=True)
    assert sync_rep.blocked is True
    claude_sync = next(i for i in sync_rep.items if i.target == "claude")
    assert claude_sync.status == SyncStatus.CONFLICT
    assert "symbolic link" in claude_sync.detail
    assert outside_secret.read_bytes() == b"DO NOT TOUCH EXTERNAL FILE\n"

    chk_rep = run_check(cfg_path)
    assert not chk_rep.ok
    claude_chk = next(i for i in chk_rep.items if i.target == "claude")
    assert claude_chk.status == CheckStatus.CONFLICT
    assert "symbolic link" in claude_chk.reason

    cln_rep = run_clean(cfg_path)
    claude_cln = next(i for i in cln_rep.items if i.target == "claude")
    assert claude_cln.status == CleanStatus.SKIPPED
    assert "symbolic link" in claude_cln.detail
    assert outside_secret.exists()
    assert outside_secret.read_bytes() == b"DO NOT TOUCH EXTERNAL FILE\n"


def test_write_utf8_lf_umask_permission_preservation_and_temp_cleanup(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Stage 3 hardening:
    1. New files apply (0o666 & ~umask) rather than mkstemp's 0o600 default.
    2. Existing files preserve their prior (st_mode & 0o777) permissions across atomic os.replace.
    3. Any exception during write/replace closes fd and unlinks the .rulesync-tmp-* file.
    """
    recorded_chmods: list[int] = []
    real_chmod = os.chmod

    def _spy_chmod(p: str | os.PathLike[str], mode: int) -> None:
        recorded_chmods.append(mode)
        real_chmod(p, mode)

    monkeypatch.setattr(os, "chmod", _spy_chmod)

    # 1. New file honors process umask (e.g. umask 0o022 -> 0o644)
    monkeypatch.setattr(os, "umask", lambda _m: 0o022)
    target = tmp_project / "AGENTS.md"
    write_utf8_lf(target, "# Hello\r\n")
    assert recorded_chmods[-1] == 0o644
    assert target.read_bytes() == b"# Hello\n"

    # 2. Existing file preserves its st_mode & 0o777 (e.g. 0o750)
    real_lstat = os.lstat

    class _FakeStat:
        def __init__(self, base: os.stat_result, custom_mode: int) -> None:
            self._base = base
            self.st_mode = (stat.S_IFMT(base.st_mode)) | custom_mode

        def __getattr__(self, item: str) -> object:
            return getattr(self._base, item)

    def _mock_lstat(p: str | os.PathLike[str]) -> object:
        st = real_lstat(p)
        if os.path.normcase(os.fspath(p)) == os.path.normcase(str(target)):
            return _FakeStat(st, 0o750)
        return st

    monkeypatch.setattr(os, "lstat", _mock_lstat)
    write_utf8_lf(target, "# Updated\n")
    assert recorded_chmods[-1] == 0o750
    assert target.read_bytes() == b"# Updated\n"
    monkeypatch.setattr(os, "lstat", real_lstat)

    # 3. Failure during os.replace leaves existing file intact and removes .rulesync-tmp-*
    def _boom_replace(_src: str | os.PathLike[str], _dst: str | os.PathLike[str]) -> None:
        raise OSError("simulated atomic replace failure")

    monkeypatch.setattr(os, "replace", _boom_replace)
    with pytest.raises(OSError, match="simulated atomic replace failure"):
        write_utf8_lf(target, "# Should not land\n")

    assert target.read_bytes() == b"# Updated\n"
    leftover_tmps = list(tmp_project.glob(".rulesync-tmp-*"))
    assert leftover_tmps == []

