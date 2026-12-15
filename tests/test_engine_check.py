"""Unit tests for the check engine across all drift, missing, and unmanaged scenarios."""

from __future__ import annotations

from pathlib import Path

from rulesync.engine import CheckStatus, run_check, run_init, run_sync


def test_tc_chk_01_fresh_sync_passes_check(tmp_project: Path) -> None:
    """TC-CHK-01: Immediate check after sync reports all OK."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)
    run_sync(cfg_path)

    report = run_check(cfg_path)
    assert report.ok is True
    assert report.issue_count == 0
    assert all(item.status == CheckStatus.OK for item in report.items)


def test_tc_chk_02_missing_target_and_source_updated_drift(tmp_project: Path) -> None:
    """TC-CHK-02: Deleted target reports MISSING; updated source file reports DRIFT (source updated)."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)
    run_sync(cfg_path)

    (tmp_project / "AGENTS.md").unlink()
    missing_rep = run_check(cfg_path)
    assert not missing_rep.ok
    agents_item = next(i for i in missing_rep.items if i.target == "agents")
    assert agents_item.status == CheckStatus.MISSING

    run_sync(cfg_path)
    source_file = tmp_project / ".rulesync" / "rules.md"
    source_file.write_bytes(b"# Updated Source Rules\n\n- Brand new policy.\n")

    drift_rep = run_check(cfg_path)
    assert not drift_rep.ok
    claude_item = next(i for i in drift_rep.items if i.target == "claude")
    assert claude_item.status == CheckStatus.DRIFT
    assert "source updated" in claude_item.reason


def test_tc_chk_03_tampered_target_body_preserving_header_detected(tmp_project: Path) -> None:
    """TC-CHK-03: Hand-editing target body while leaving line-1 sha256 intact MUST report DRIFT."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)
    run_sync(cfg_path)

    claude_path = tmp_project / "CLAUDE.md"
    original = claude_path.read_text(encoding="utf-8")
    tampered = original + "\n- Sneaky manual edit directly in CLAUDE.md\n"
    claude_path.write_bytes(tampered.encode("utf-8"))

    report = run_check(cfg_path, include_diff=True)
    assert not report.ok
    claude_item = next(i for i in report.items if i.target == "claude")
    assert claude_item.status == CheckStatus.DRIFT
    assert "target modified locally" in claude_item.reason
    assert "+- Sneaky manual edit directly in CLAUDE.md" in claude_item.diff


def test_tc_chk_04_cursor_config_option_change_detected_as_drift(tmp_project: Path) -> None:
    """TC-CHK-04: Changing cursor.options.description in .rulesync.yaml without syncing reports DRIFT."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)
    run_sync(cfg_path)

    cfg_text = cfg_path.read_text(encoding="utf-8").replace(
        "Project coding standards and rules managed by rulesync",
        "Updated architectural rules description",
    )
    cfg_path.write_bytes(cfg_text.encode("utf-8"))

    report = run_check(cfg_path, include_diff=True)
    assert not report.ok
    cursor_item = next(i for i in report.items if i.target == "cursor")
    assert cursor_item.status == CheckStatus.DRIFT
    assert "Updated architectural rules description" in cursor_item.diff


def test_tc_chk_05_crlf_line_endings_and_bom_detected_as_drift(tmp_project: Path) -> None:
    """TC-CHK-05: Replacing LF with CRLF in a managed file reports CRLF DRIFT."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)
    run_sync(cfg_path)

    claude_path = tmp_project / "CLAUDE.md"
    lf_bytes = claude_path.read_bytes()
    crlf_bytes = lf_bytes.replace(b"\n", b"\r\n")
    claude_path.write_bytes(crlf_bytes)

    report = run_check(cfg_path, include_diff=True)
    assert not report.ok
    claude_item = next(i for i in report.items if i.target == "claude")
    assert claude_item.status == CheckStatus.DRIFT
    assert "CRLF" in claude_item.reason
    assert "CRLF" in claude_item.diff


def test_tc_chk_06_unmanaged_handwritten_file_detected(tmp_project: Path) -> None:
    """TC-CHK-06: Handwritten file without managed marker reports UNMANAGED."""
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)
    (tmp_project / "CLAUDE.md").write_bytes(b"# Handwritten Claude file\n")

    report = run_check(cfg_path, requested_targets=["claude"])
    assert not report.ok
    assert report.items[0].status == CheckStatus.UNMANAGED


def test_check_diff_preserves_markdown_list_context_leading_space_and_brackets(
    tmp_project: Path,
) -> None:
    """
    Regression test: unified diff generated for unordered Markdown lists ('- item')
    must preserve the leading context space (' - item') and keep bracket syntax verbatim.
    """
    cfg_path = tmp_project / ".rulesync.yaml"
    run_init(cfg_path)

    source_file = tmp_project / ".rulesync" / "rules.md"
    source_file.write_bytes(
        b"# Team Rules\n\n"
        b"- Keep [bold]literal[/bold] tags intact.\n"
        b"- Reference [link](https://example.com) and [TODO] markers.\n"
        b"- Old bullet to remove.\n"
    )
    run_sync(cfg_path)

    claude_path = tmp_project / "CLAUDE.md"
    tampered = claude_path.read_text(encoding="utf-8").replace(
        "- Old bullet to remove.\n",
        "- New bullet with [bold]literal[/bold] and [link](https://example.com).\n",
    )
    claude_path.write_bytes(tampered.encode("utf-8"))

    report = run_check(cfg_path, requested_targets=["claude"], include_diff=True)
    assert not report.ok
    claude_item = report.items[0]
    assert claude_item.status == CheckStatus.DRIFT

    diff_lines = claude_item.diff.split("\n")
    assert " - Keep [bold]literal[/bold] tags intact." in diff_lines
    assert " - Reference [link](https://example.com) and [TODO] markers." in diff_lines
    assert "-- Old bullet to remove." in diff_lines
    assert (
        "+- New bullet with [bold]literal[/bold] and [link](https://example.com)."
        in diff_lines
    )

