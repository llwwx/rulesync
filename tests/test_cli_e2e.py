"""End-to-end CLI tests verifying flags, output formatting, and exit code contracts (0 / 1 / 2)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import io
from pathlib import Path

import pytest

from rulesync import __version__
from rulesync.cli import run_cli
from tests.helpers import assert_pure_utf8_lf


@dataclass(frozen=True, slots=True)
class CliResult:
    exit_code: int
    output: str


def invoke_cli(args: Sequence[str]) -> CliResult:
    buf = io.StringIO()
    code = run_cli(args, stdout=buf, stderr=buf)
    return CliResult(exit_code=code, output=buf.getvalue())


def test_cli_version_help_and_argparse_exit_2() -> None:
    for flag in ("--version", "-V"):
        res_ver = invoke_cli([flag])
        assert res_ver.exit_code == 0
        assert f"rulesync {__version__}" in res_ver.output

    res_help = invoke_cli(["--help"])
    assert res_help.exit_code == 0
    for cmd in ("init", "sync", "check", "clean"):
        assert cmd in res_help.output

    res_no_args = invoke_cli([])
    assert res_no_args.exit_code == 0
    assert "Usage:" in res_no_args.output

    res_bad_arg = invoke_cli(["--nonexistent-option"])
    assert res_bad_arg.exit_code == 2


def test_tc_init_01_02_03_cli_init_and_import_and_force(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """TC-INIT-01, TC-INIT-02, TC-INIT-03: init default, --from .mdc stripping, and --force."""
    monkeypatch.chdir(tmp_project)

    res = invoke_cli(["init", "--no-color"])
    assert res.exit_code == 0
    assert_pure_utf8_lf(tmp_project / ".rulesync.yaml")
    assert_pure_utf8_lf(tmp_project / ".rulesync" / "rules.md")

    res_conflict = invoke_cli(["init", "--no-color"])
    assert res_conflict.exit_code == 1
    assert "already exist" in res_conflict.output

    legacy_mdc = tmp_project / "legacy.mdc"
    legacy_mdc.write_bytes(
        b"---\r\n"
        b"description: Legacy Cursor Rule\r\n"
        b"alwaysApply: true\r\n"
        b"---\r\n"
        b"# Imported Rule Heading\r\n- Always validate inputs.\r\n"
    )
    res_import = invoke_cli(["init", "--from", "legacy.mdc", "--force", "--no-color"])
    assert res_import.exit_code == 0
    imported_body = assert_pure_utf8_lf(tmp_project / ".rulesync" / "rules.md")
    assert imported_body == "# Imported Rule Heading\n- Always validate inputs.\n"
    assert "alwaysApply" not in imported_body


def test_cli_full_lifecycle_from_external_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revision 3 E2E: Full init -> sync -> check -> drift -> clean via -c at root and subcommand."""
    external_cwd = tmp_path / "caller_cwd"
    external_cwd.mkdir()
    target_repo = tmp_path / "projects" / "my_service"
    target_repo.mkdir(parents=True)

    monkeypatch.chdir(external_cwd)
    cfg_arg = str(target_repo / ".rulesync.yaml")

    # Root-level -c and --no-color before subcommand
    r_init = invoke_cli(["-c", cfg_arg, "--no-color", "init"])
    assert r_init.exit_code == 0
    assert list(external_cwd.iterdir()) == []
    assert (target_repo / ".rulesync.yaml").is_file()
    assert (target_repo / ".rulesync" / "rules.md").is_file()

    # Subcommand-level -c and --no-color
    r_chk_before = invoke_cli(["check", "-c", cfg_arg, "--no-color"])
    assert r_chk_before.exit_code == 1
    assert "MISSING" in r_chk_before.output

    r_sync = invoke_cli(["sync", "-c", cfg_arg, "--no-color"])
    assert r_sync.exit_code == 0
    assert (target_repo / "CLAUDE.md").is_file()
    assert (target_repo / ".cursor" / "rules" / "project.mdc").is_file()

    r_chk_ok = invoke_cli(["-c", cfg_arg, "check", "--no-color"])
    assert r_chk_ok.exit_code == 0
    assert "All 4 target(s) are in sync." in r_chk_ok.output

    claude_file = target_repo / "CLAUDE.md"
    claude_file.write_bytes(claude_file.read_bytes() + b"\nManual drift line\n")
    r_chk_drift = invoke_cli(["check", "-c", cfg_arg, "--diff", "--no-color"])
    assert r_chk_drift.exit_code == 1
    assert "DRIFT" in r_chk_drift.output
    assert "+Manual drift line" in r_chk_drift.output

    r_sync_gemini = invoke_cli(["sync", "-c", cfg_arg, "-t", "gemini", "--no-color"])
    assert r_sync_gemini.exit_code == 0
    assert (target_repo / "GEMINI.md").is_file()

    r_clean = invoke_cli(["clean", "-c", cfg_arg, "--no-color"])
    assert r_clean.exit_code == 0
    assert not (target_repo / "CLAUDE.md").exists()
    assert not (target_repo / "GEMINI.md").exists()
    assert list(external_cwd.iterdir()) == []


def test_cli_exit_code_2_on_config_and_target_errors(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Exit code 2 contract: missing config, path collision, unknown/undeclared -t, missing source."""
    monkeypatch.chdir(tmp_project)

    assert invoke_cli(["sync", "--no-color"]).exit_code == 2
    assert invoke_cli(["check", "--no-color"]).exit_code == 2
    assert invoke_cli(["clean", "--no-color"]).exit_code == 2

    (tmp_project / "CLAUDE.md").write_bytes(b"# Rules\n")
    (tmp_project / ".rulesync.yaml").write_bytes(
        b"version: 1\nsource: CLAUDE.md\ntargets:\n  claude: true\n"
    )
    res_collision = invoke_cli(["sync", "--no-color"])
    assert res_collision.exit_code == 2
    assert "collides with source file" in res_collision.output

    (tmp_project / ".rulesync.yaml").write_bytes(
        b"version: 1\nsource: .rulesync/missing.md\ntargets:\n  claude: true\n"
    )
    res_missing_src = invoke_cli(["sync", "--no-color"])
    assert res_missing_src.exit_code == 2
    assert "Source rules file not found" in res_missing_src.output

    (tmp_project / ".rulesync").mkdir()
    (tmp_project / ".rulesync" / "missing.md").write_bytes(b"# Rules\n")

    res_undeclared = invoke_cli(["sync", "-t", "gemini", "--no-color"])
    assert res_undeclared.exit_code == 2
    assert "not declared under 'targets'" in res_undeclared.output

    res_unknown = invoke_cli(["check", "-t", "foo", "--no-color"])
    assert res_unknown.exit_code == 2
    assert "Unknown target 'foo'" in res_unknown.output


def test_cli_check_diff_preserves_list_context_indent_and_rich_markup_literals(
    tmp_project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Stage 2 Regression E2E:
    1. Context lines for '- item' unordered lists keep full 6-space indent + 1-space diff prefix.
    2. Literal bracket tags ('[bold]literal[/bold]', '[/]', '\\[TODO]') and Markdown links
       ('[link](https://example.com)') render verbatim without exceptions.
    """
    monkeypatch.chdir(tmp_project)
    assert invoke_cli(["init", "--no-color"]).exit_code == 0

    source_file = tmp_project / ".rulesync" / "rules.md"
    source_file.write_bytes(
        b"# Rules\n\n"
        b"- Keep [bold]literal[/bold] and [/] verbatim.\n"
        b"- Follow [link](https://example.com) and \\[TODO] notes.\n"
        b"- Replace this list item.\n"
    )
    assert invoke_cli(["sync", "-t", "claude", "--no-color"]).exit_code == 0

    claude_path = tmp_project / "CLAUDE.md"
    updated = claude_path.read_text(encoding="utf-8").replace(
        "- Replace this list item.\n",
        "- Added [bold]literal[/bold] with [link](https://example.com).\n",
    )
    claude_path.write_bytes(updated.encode("utf-8"))

    res_default = invoke_cli(["check", "-t", "claude", "--diff"])
    assert res_default.exit_code == 1

    res_plain = invoke_cli(["check", "-t", "claude", "--diff", "--no-color"])
    assert res_plain.exit_code == 1
    out_lines = res_plain.output.splitlines()

    assert "      --- expected/CLAUDE.md" in out_lines
    assert "      +++ actual/CLAUDE.md" in out_lines
    assert "       - Keep [bold]literal[/bold] and [/] verbatim." in out_lines
    assert "       - Follow [link](https://example.com) and \\[TODO] notes." in out_lines
    assert "      -- Replace this list item." in out_lines
    assert "      +- Added [bold]literal[/bold] with [link](https://example.com)." in out_lines


def test_init_source_with_yaml_metacharacters_round_trips(tmp_project: Path) -> None:
    from rulesync.config import load_config

    cfg = tmp_project / ".rulesync.yaml"
    source = "team rules # 研究.md"
    assert invoke_cli(["-c", str(cfg), "init", "--source", source]).exit_code == 0
    assert load_config(cfg).source_rel_posix == source
    assert invoke_cli(["-c", str(cfg), "sync"]).exit_code == 0
    assert invoke_cli(["-c", str(cfg), "check"]).exit_code == 0
