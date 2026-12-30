"""Protect managed output while allowing routine source refreshes."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rulesync import ConfigError
from rulesync.adapters import ADAPTER_REGISTRY, CanonicalRuleSet, TargetConfig, normalize_text, sha256_text
from rulesync.cli import run_cli
from rulesync.engine import SyncStatus, run_check, run_init, run_sync


@pytest.fixture
def config(tmp_project: Path) -> Path:
    cfg = tmp_project / ".rulesync.yaml"
    run_init(cfg)
    assert not run_sync(cfg, protect_edits=True).blocked
    return cfg


def snapshot(project: Path) -> dict[Path, tuple[bytes, int]]:
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in project.rglob("*") if p.is_file()}


@pytest.mark.parametrize("dry_run", [False, True])
def test_source_and_local_edits_block_creates_and_updates(config: Path, dry_run: bool) -> None:
    root = config.parent
    agents = root / "AGENTS.md"
    agents.write_bytes(agents.read_bytes() + b"Local edit\n")
    (root / "CLAUDE.md").unlink()
    (root / ".rulesync/rules.md").write_bytes(b"# New rule\n")
    before = snapshot(root)
    report = run_sync(config, protect_edits=True, dry_run=dry_run)
    assert report.blocked and report.dry_run is dry_run
    plan = {item.target: item for item in report.items}
    assert plan["agents"].status == SyncStatus.CONFLICT
    assert "check --diff" in plan["agents"].reason
    assert plan["claude"].status == SyncStatus.WOULD_CREATE
    assert plan["cursor"].status == SyncStatus.WOULD_UPDATE
    checked = {item.target: item for item in run_check(config, include_diff=True).items}
    assert "target modified locally" in checked["agents"].reason
    assert "Source digest also differs" in checked["agents"].reason
    assert "Local edit" in checked["agents"].diff
    assert "source updated" in checked["cursor"].reason
    assert snapshot(root) == before


@pytest.mark.parametrize("old", [b"", b"\n# Rules\n", b"---\nkey: value\n---\n\n# Rules\n"])
def test_clean_source_refresh_and_encoding_repair(config: Path, old: bytes) -> None:
    root = config.parent
    source = root / ".rulesync/rules.md"
    source.write_bytes(old)
    for item in run_sync(config, protect_edits=True).items:
        assert item.status == SyncStatus.UPDATED
        path = root / item.rel_path
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes().replace(b"\n", b"\r\n"))
    source.write_bytes(b"# New rules\n")
    refreshed = run_sync(config, protect_edits=True)
    assert not refreshed.blocked and all(it.status == SyncStatus.UPDATED for it in refreshed.items)
    assert run_check(config).ok
    before = snapshot(root)
    assert all(it.status == SyncStatus.UNCHANGED for it in run_sync(config, protect_edits=True).items)
    assert snapshot(root) == before


@pytest.mark.parametrize("edit_config", [False, True])
def test_cursor_options_and_manual_frontmatter_both_need_review(config: Path, edit_config: bool) -> None:
    path = config if edit_config else config.parent / ".cursor/rules/project.mdc"
    path.write_bytes(path.read_bytes().replace(b"Project coding standards", b"Local standards"))
    before = snapshot(config.parent)
    result = run_sync(config, protect_edits=True)
    (conflict,) = (it for it in result.items if it.status == SyncStatus.CONFLICT)
    assert result.blocked and conflict.target == "cursor"
    assert "frontmatter" in conflict.reason
    assert snapshot(config.parent) == before
    assert not run_sync(config, requested_targets=["cursor"]).blocked
    assert run_check(config).ok


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b"source: .rulesync/rules.md", b"source: other.md"),
        (b"-->\n\n", b"-->\n"),
        (b"managed:v1", b"managed:v" + b"9" * 5000),
        (b"# Project", b"\xffProject"),
    ],
    ids=["source-label", "separator", "malformed-version", "invalid-utf8"],
)
def test_changed_marker_or_layout_fails_closed(config: Path, old: bytes, new: bytes) -> None:
    path = config.parent / "AGENTS.md"
    assert old in path.read_bytes()
    path.write_bytes(path.read_bytes().replace(old, new))
    before = snapshot(config.parent)
    assert run_sync(config, protect_edits=True).blocked
    assert not run_check(config).ok
    assert snapshot(config.parent) == before


def test_cli_scope_conflict_and_mutually_exclusive_policies(config: Path) -> None:
    path = config.parent / "CLAUDE.md"
    path.write_bytes(path.read_bytes() + b"Local rule\n")
    args = ["-c", str(config), "sync", "--protect-edits"]
    out = io.StringIO()
    assert run_cli(args, stdout=out) == 1
    assert "No files were modified." in out.getvalue()
    assert run_cli([*args, "-t", "agents,cursor"], stdout=out) == 0
    assert run_cli([*args, "--force"], stderr=out) == 2
    with pytest.raises(ConfigError, match="--protect-edits"):
        run_sync(config, protect_edits=True, force=True)
    assert path.read_bytes().endswith(b"Local rule\n")


@given(st.text(max_size=120), st.sampled_from(list(ADAPTER_REGISTRY)))
def test_generated_bodies_survive_guard_under_source_updates(text: str, name: str) -> None:
    spec = ADAPTER_REGISTRY[name]
    cfg = TargetConfig(name)
    previous = normalize_text(text)
    paths = ("rules/研发% notes.md",)
    rendered = spec.render(CanonicalRuleSet(paths, previous, sha256_text(previous)), cfg)
    header = spec.parse_managed_header(rendered)
    assert header is not None
    newer = CanonicalRuleSet(paths, "new\n", sha256_text("new\n"))
    assert not spec.managed_edit_reason(rendered, header, newer, cfg)
    assert spec.managed_edit_reason(rendered + "local\n", header, newer, cfg)
