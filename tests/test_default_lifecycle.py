"""Exercise checks against a config outside the current working directory."""

from pathlib import Path

import pytest

from rulesync.engine import CheckStatus, SyncStatus, run_check, run_init, run_sync


@pytest.mark.parametrize("change", ["edit", "crlf", "remove"])
def test_one_changed_target_isolated_and_restored(tmp_path: Path, monkeypatch, change: str) -> None:
    root = tmp_path / "project"
    root.mkdir()
    config = root / ".rulesync.yaml"
    monkeypatch.chdir(tmp_path)
    run_init(config)
    initial = run_sync(config)
    assert len(initial.items) == 4
    assert all(item.status == SyncStatus.CREATED for item in initial.items)
    assert not (tmp_path / "AGENTS.md").exists()
    assert run_check(config).ok

    path = root / "AGENTS.md"
    saved = path.read_bytes()
    other = root / "CLAUDE.md"
    timestamp = other.stat().st_mtime_ns
    if change == "remove":
        path.unlink()
    elif change == "edit":
        path.write_bytes(saved + b"Local edit\n")
    else:
        path.write_bytes(saved.replace(b"\n", b"\r\n"))
    observed = path.read_bytes() if path.exists() else None
    check = run_check(config, include_diff=True)
    assert check.issue_count == 1 and not check.ok
    (issue,) = (item for item in check.items if item.status != CheckStatus.OK)
    assert issue.target == "agents"
    assert issue.status == (CheckStatus.MISSING if change == "remove" else CheckStatus.DRIFT)
    if change == "edit":
        assert "Local edit" in issue.diff

    plan = run_sync(config, dry_run=True)
    assert not plan.blocked and plan.dry_run
    assert (path.read_bytes() if path.exists() else None) == observed
    result = run_sync(config)
    assert sum(item.status == SyncStatus.UNCHANGED for item in result.items) == 3
    assert path.read_bytes() == saved and other.stat().st_mtime_ns == timestamp
    assert run_check(config).ok
