"""Unit tests for all 7 built-in adapters and Cursor .mdc frontmatter serialization."""

from __future__ import annotations

from typing import Any

import pytest
import yaml

from rulesync import ConfigError
from rulesync.adapters import (
    ADAPTER_REGISTRY,
    CanonicalRuleSet,
    TargetConfig,
    find_frontmatter_end_line,
    get_adapter,
    list_adapter_names,
    sha256_text,
)

EXPECTED_BUILTIN_OUTPUTS = {
    "agents": "AGENTS.md",
    "claude": "CLAUDE.md",
    "gemini": "GEMINI.md",
    "copilot": ".github/copilot-instructions.md",
    "cursor-legacy": ".cursorrules",
    "windsurf": ".windsurfrules",
    "cursor": ".cursor/rules/project.mdc",
}


def _sample_ruleset() -> CanonicalRuleSet:
    body = "# Engineering Rules\n\n- Write deterministic tests.\n"
    return CanonicalRuleSet(
        source_paths=(".rulesync/rules.md",),
        body=body,
        source_sha256=sha256_text(body),
    )


def test_tc_adp_01_all_seven_builtin_adapters_registered_and_render_lf() -> None:
    """TC-ADP-01: All 7 built-in adapters exist with expected defaults and pure LF output."""
    assert set(list_adapter_names()) == set(EXPECTED_BUILTIN_OUTPUTS)
    ruleset = _sample_ruleset()

    for name, expected_default in EXPECTED_BUILTIN_OUTPUTS.items():
        adapter = ADAPTER_REGISTRY[name]
        assert adapter.default_output == expected_default

        rendered = adapter.render(ruleset, TargetConfig(name=name))
        assert "\r" not in rendered
        assert rendered.endswith("\n")
        assert not rendered.endswith("\n\n")

        header = adapter.parse_managed_header(rendered)
        assert header is not None
        assert header.source_sha256 == ruleset.source_sha256
        assert header.source_label == ".rulesync/rules.md"


def test_tc_adp_02_and_rev2_cursor_mdc_frontmatter_and_empty_globs_scalar() -> None:
    """TC-ADP-02 & Revision 2: Cursor .mdc starts with '---' and renders None globs as 'globs:'."""
    cursor = get_adapter("cursor")
    ruleset = _sample_ruleset()

    # Unset globs -> must render strictly as 'globs:' (NOT 'globs: null' and no trailing spaces)
    rendered_unset = cursor.render(
        ruleset,
        TargetConfig(
            name="cursor",
            options={"description": "Global standards", "always_apply": True},
        ),
    )
    lines = rendered_unset.splitlines()
    assert lines[0] == "---"
    assert "globs:" in lines
    assert "globs: null" not in rendered_unset
    assert "globs: ~" not in rendered_unset

    fm_end = find_frontmatter_end_line(lines)
    assert fm_end is not None
    yaml_block = "\n".join(lines[1:fm_end])
    parsed_fm = yaml.safe_load(yaml_block)
    assert parsed_fm == {
        "description": "Global standards",
        "globs": None,
        "alwaysApply": True,
    }
    assert lines[fm_end + 1].startswith("<!-- rulesync:managed:v1 ")

    # globs as list[str]
    rendered_list = cursor.render(
        ruleset,
        TargetConfig(
            name="cursor",
            options={
                "description": "Python files",
                "globs": ["src/**/*.py", "tests/**/*.py"],
                "always_apply": False,
            },
        ),
    )
    lines_list = rendered_list.splitlines()
    fm_end_list = find_frontmatter_end_line(lines_list)
    assert fm_end_list is not None
    parsed_list_fm = yaml.safe_load("\n".join(lines_list[1:fm_end_list]))
    assert parsed_list_fm == {
        "description": "Python files",
        "globs": ["src/**/*.py", "tests/**/*.py"],
        "alwaysApply": False,
    }


@pytest.mark.parametrize(
    ("bad_options", "expected_msg"),
    [
        ({"unknown_key": 1}, "Unknown option"),
        ({"description": 123}, "'description' for target 'cursor': must be a string"),
        ({"description": None}, "'description' for target 'cursor': must be a string"),
        ({"globs": 123}, "'globs' for target 'cursor': must be null, a string, or a list of strings"),
        ({"globs": True}, "'globs' for target 'cursor': must be null, a string, or a list of strings"),
        (
            {"globs": ["ok/*.py", 42]},
            "'globs' for target 'cursor': must be null, a string, or a list of strings",
        ),
        ({"always_apply": "yes"}, "'always_apply' for target 'cursor': must be a boolean"),
        ({"always_apply": 1}, "'always_apply' for target 'cursor': must be a boolean"),
        ({"always_apply": None}, "'always_apply' for target 'cursor': must be a boolean"),
    ],
)
def test_tc_adp_03_and_rev2_cursor_strict_option_types(
    bad_options: dict[str, Any], expected_msg: str
) -> None:
    """TC-ADP-03 & Revision 2: Cursor strict option type validation raises ConfigError."""
    cursor = get_adapter("cursor")
    with pytest.raises(ConfigError, match=expected_msg):
        cursor.validate_options(bad_options)


def test_standard_adapter_rejects_any_options() -> None:
    claude = get_adapter("claude")
    with pytest.raises(ConfigError, match="does not accept options"):
        claude.validate_options({"foo": "bar"})
