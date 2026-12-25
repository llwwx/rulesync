"""Unit tests for configuration loading, schema validation, path traversal, and collisions."""

from __future__ import annotations

from pathlib import Path

import pytest

from rulesync import ConfigError
from rulesync.config import load_config


def _write_cfg(project_dir: Path, yaml_content: str) -> Path:
    cfg_path = project_dir / ".rulesync.yaml"
    cfg_path.write_bytes(yaml_content.encode("utf-8"))
    return cfg_path


def test_tc_cfg_01_boolean_shorthand_and_mapping_mixed(tmp_project: Path) -> None:
    """TC-CFG-01: Boolean shorthand and full dictionary target entries parse cleanly."""
    cfg_path = _write_cfg(
        tmp_project,
        """\
version: 1
source: .rulesync/rules.md
targets:
  claude: true
  gemini: false
  cursor:
    enabled: true
    output: .cursor/rules/00-core.mdc
    options:
      description: "Core rules"
      globs: "**/*.py"
      always_apply: false
""",
    )
    cfg = load_config(cfg_path)
    assert cfg.version == 1
    assert cfg.project_root == tmp_project.resolve()
    assert cfg.source_rel_posix == ".rulesync/rules.md"
    assert cfg.targets["claude"].enabled is True
    assert cfg.targets["claude"].output is None
    assert cfg.targets["gemini"].enabled is False
    assert cfg.targets["cursor"].output == ".cursor/rules/00-core.mdc"
    assert cfg.targets["cursor"].options == {
        "description": "Core rules",
        "globs": "**/*.py",
        "always_apply": False,
    }


@pytest.mark.parametrize(
    ("bad_yaml", "expected_pattern"),
    [
        ("version: 2\nsource: a.md\ntargets:\n  claude: true\n", "Unsupported configuration 'version'"),
        ("version: true\nsource: a.md\ntargets:\n  claude: true\n", "Unsupported configuration 'version'"),
        ("version: 1\nsource: a.md\ntargets: [claude]\n", "must be a non-empty mapping"),
        ("version: 1\nsource: a.md\ntargets: {}\n", "must be a non-empty mapping"),
        (
            "version: 1\nsource: a.md\ntargets:\n  unknown_tool: true\n",
            "Unknown target adapter 'unknown_tool'",
        ),
        ("version: 1\nsource: a.md\nextra: 1\ntargets:\n  claude: true\n", "Unknown top-level field"),
        ("version: 1\n:\nbad_yaml: [\n", "Invalid YAML syntax"),
    ],
)
def test_tc_cfg_02_invalid_schema_and_syntax(tmp_project: Path, bad_yaml: str, expected_pattern: str) -> None:
    """TC-CFG-02: Invalid versions, malformed YAML, and unknown adapters raise ConfigError."""
    cfg_path = _write_cfg(tmp_project, bad_yaml)
    with pytest.raises(ConfigError, match=expected_pattern):
        load_config(cfg_path)


@pytest.mark.parametrize(
    "evil_path",
    [
        "../secret.md",
        "../../outside.md",
        "/etc/passwd",
        "C:/Windows/System32/evil.md",
        ".",
    ],
)
def test_tc_cfg_03_path_traversal_guard(tmp_project: Path, evil_path: str) -> None:
    """TC-CFG-03: Source or target output escaping project_root raises ConfigError."""
    cfg_src = _write_cfg(
        tmp_project,
        f"version: 1\nsource: '{evil_path}'\ntargets:\n  claude: true\n",
    )
    with pytest.raises(ConfigError):
        load_config(cfg_src)

    cfg_out = _write_cfg(
        tmp_project,
        f"version: 1\nsource: rules.md\ntargets:\n  claude:\n    output: '{evil_path}'\n",
    )
    with pytest.raises(ConfigError):
        load_config(cfg_out)


def test_rev1_collision_between_target_output_and_source(tmp_project: Path) -> None:
    """Revision 1: Target output colliding with source path must raise ConfigError."""
    # Collision via default output (CLAUDE.md == ./CLAUDE.md)
    cfg_default = _write_cfg(
        tmp_project,
        """\
version: 1
source: ./CLAUDE.md
targets:
  claude: true
""",
    )
    with pytest.raises(ConfigError, match="collides with source file"):
        load_config(cfg_default)

    # Collision via custom output
    cfg_custom = _write_cfg(
        tmp_project,
        """\
version: 1
source: .rulesync/rules.md
targets:
  agents:
    enabled: true
    output: .rulesync/rules.md
""",
    )
    with pytest.raises(ConfigError, match="collides with source file"):
        load_config(cfg_custom)


def test_rev1_collision_between_two_targets(tmp_project: Path) -> None:
    """Revision 1: Any two targets resolving to the same output path must raise ConfigError."""
    cfg_dup = _write_cfg(
        tmp_project,
        """\
version: 1
source: .rulesync/rules.md
targets:
  agents: true
  claude:
    enabled: false
    output: ./AGENTS.md
""",
    )
    with pytest.raises(ConfigError, match="Duplicate target output path"):
        load_config(cfg_dup)


def test_rev3_project_root_anchored_to_config_parent_not_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Revision 3: project_root is strictly config_path.resolve().parent regardless of cwd."""
    unrelated_cwd = tmp_path / "unrelated_cwd"
    unrelated_cwd.mkdir()
    real_repo = tmp_path / "nested" / "real_repo"
    real_repo.mkdir(parents=True)

    cfg_path = _write_cfg(
        real_repo,
        """\
version: 1
source: .rulesync/rules.md
targets:
  claude: true
""",
    )

    monkeypatch.chdir(unrelated_cwd)
    rel_arg = Path("..") / "nested" / "real_repo" / ".rulesync.yaml"
    cfg = load_config(rel_arg)

    assert cfg.project_root == real_repo.resolve()
    assert cfg.config_path == cfg_path.resolve()
    assert cfg.source_path == (real_repo / ".rulesync" / "rules.md").resolve()


def test_unhashable_yaml_key_has_config_error(tmp_project: Path) -> None:
    cfg = _write_cfg(tmp_project, "version: 1\nsource: a.md\ntargets:\n  ? [claude, agents]\n  : true\n")
    with pytest.raises(ConfigError, match="unhashable key"):
        load_config(cfg)


def test_nested_target_paths_cannot_partially_write(tmp_project: Path) -> None:
    from rulesync.engine import run_sync

    (tmp_project / "source.md").write_text("# rules", encoding="utf-8")
    cfg = _write_cfg(
        tmp_project,
        "version: 1\nsource: source.md\ntargets:\n  agents:\n    output: nested\n"
        "  claude:\n    output: nested/file.md\n",
    )
    with pytest.raises(ConfigError, match="Target output path collision"):
        run_sync(cfg)
    assert not (tmp_project / "nested").exists()


def test_nonregular_config_source_and_output_rejected(tmp_project: Path) -> None:
    import os

    from rulesync import ConflictError
    from rulesync.engine import run_check, run_init, run_sync

    if not hasattr(os, "mkfifo"):
        pytest.skip("named pipe creation requires a POSIX filesystem")
    cfg = tmp_project / ".rulesync.yaml"
    os.mkfifo(cfg)
    with pytest.raises(ConfigError, match="not a regular file"):
        load_config(cfg)
    with pytest.raises(ConflictError, match="not a regular file"):
        run_init(cfg, force=True)
    cfg.unlink()
    cfg = _write_cfg(tmp_project, "version: 1\nsource: source.md\ntargets:\n  claude: true\n")
    source = tmp_project / "source.md"
    os.mkfifo(source)
    with pytest.raises(ConfigError, match="not a regular file"):
        run_check(cfg)
    source.unlink()
    source.write_text("# Rules", encoding="utf-8")
    os.mkfifo(tmp_project / "CLAUDE.md")
    assert run_sync(cfg, force=True).blocked
