"""Property-based tests (Hypothesis) and red-team counterexample regressions for rulesync."""

from __future__ import annotations

import io
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from rulesync import ConfigError, ExitCode
from rulesync.adapters import (
    ADAPTER_REGISTRY,
    CanonicalRuleSet,
    TargetConfig,
    extract_imported_body,
    find_frontmatter_end_line,
    format_managed_header,
    get_adapter,
    normalize_posix_label,
    normalize_text,
    parse_first_line_header,
    sha256_text,
)
from rulesync.cli import run_cli
from rulesync.config import load_config
from rulesync.engine import CleanStatus, run_check, run_clean, run_init, run_sync

_PROP_SETTINGS = settings(
    max_examples=200,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)

_NON_BOM_TEXT = st.text().filter(lambda s: not s.startswith("\ufeff"))


# ---------------------------------------------------------------------------
# Property 1: Newline & UTF-8 BOM Normalization Invariant
# ---------------------------------------------------------------------------
@given(
    base=_NON_BOM_TEXT,
    add_bom=st.booleans(),
    newline_choices=st.lists(st.sampled_from(["\n", "\r\n", "\r"]), min_size=1, max_size=12),
    trailing_count=st.integers(min_value=0, max_value=6),
)
@_PROP_SETTINGS
def test_prop_01_newline_and_bom_normalization_invariant(
    base: str,
    add_bom: bool,
    newline_choices: list[str],
    trailing_count: int,
) -> None:
    canonical = normalize_text(base)
    canonical_sha = sha256_text(canonical)

    # Replace every existing CR/LF boundary with a random mix of LF / CRLF / CR
    unified = base.replace("\r\n", "\n").replace("\r", "\n")
    segments = unified.split("\n")
    rebuilt_parts: list[str] = []
    for idx, seg in enumerate(segments):
        rebuilt_parts.append(seg)
        if idx < len(segments) - 1:
            rebuilt_parts.append(newline_choices[idx % len(newline_choices)])
    for t_idx in range(trailing_count):
        rebuilt_parts.append(newline_choices[t_idx % len(newline_choices)])

    mutated = ("\ufeff" if add_bom else "") + "".join(rebuilt_parts)
    norm_mutated = normalize_text(mutated)

    assert norm_mutated == canonical
    assert sha256_text(norm_mutated) == canonical_sha
    assert "\r" not in norm_mutated
    assert not norm_mutated.startswith("\ufeff")
    assert norm_mutated.endswith("\n")
    if norm_mutated != "\n":
        assert not norm_mutated.endswith("\n\n")


# ---------------------------------------------------------------------------
# Property 2: Anchored Managed Header Anti-False-Positive & Clean Safety
# ---------------------------------------------------------------------------
_SAFE_FIRST_LINE = st.text(
    alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n\ufeff"),
    min_size=0,
    max_size=60,
).filter(lambda s: not s.startswith("<!--") and s != "---")


@given(
    first_line=_SAFE_FIRST_LINE,
    body_lines=st.lists(
        st.text(
            alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n"), max_size=40
        ),
        min_size=1,
        max_size=8,
    ),
    inject_indices=st.lists(st.integers(min_value=0, max_value=8), min_size=1, max_size=5),
    use_frontmatter=st.booleans(),
)
@_PROP_SETTINGS
def test_prop_02_anchored_managed_header_never_matches_body_injections(
    first_line: str,
    body_lines: list[str],
    inject_indices: list[int],
    use_frontmatter: bool,
) -> None:
    valid_marker = format_managed_header(".rulesync/rules.md", "a" * 64)
    lines = [first_line, *body_lines]
    # Inject valid markers strictly AFTER index 0 (never on the anchored line 0)
    for raw_pos in inject_indices:
        pos = 1 + (raw_pos % len(lines))
        lines.insert(pos, valid_marker)

    if use_frontmatter:
        doc = '---\ndescription: "Handwritten"\nalwaysApply: true\n---\n' + "\n".join(lines) + "\n"
        spec = get_adapter("cursor")
    else:
        doc = "\n".join(lines) + "\n"
        spec = get_adapter("claude")

    assert spec.parse_managed_header(doc) is None

    tmp = Path(tempfile.mkdtemp(prefix="prop02_"))
    try:
        (tmp / ".rulesync").mkdir()
        (tmp / ".rulesync" / "rules.md").write_bytes(b"# Source\n")
        cfg_path = tmp / ".rulesync.yaml"
        cfg_path.write_bytes(
            f"version: 1\nsource: .rulesync/rules.md\ntargets:\n  {spec.name}: true\n".encode("utf-8")
        )
        out_file = tmp / spec.default_output
        out_file.parent.mkdir(parents=True, exist_ok=True)
        raw_bytes = doc.encode("utf-8")
        out_file.write_bytes(raw_bytes)

        rep = run_clean(cfg_path)
        assert rep.items[0].status == CleanStatus.SKIPPED
        assert out_file.read_bytes() == raw_bytes
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Property 3: Cursor .mdc Arbitrary Unicode Frontmatter Round-Trip
# ---------------------------------------------------------------------------
@given(
    description=st.text(max_size=120),
    globs=st.one_of(
        st.none(),
        st.text(max_size=60),
        st.lists(st.text(max_size=40), max_size=5),
    ),
    always_apply=st.booleans(),
    raw_body=st.text(max_size=120),
)
@_PROP_SETTINGS
def test_prop_03_cursor_mdc_arbitrary_unicode_roundtrip(
    description: str,
    globs: str | list[str] | None,
    always_apply: bool,
    raw_body: str,
) -> None:
    cursor = get_adapter("cursor")
    opts: dict[str, Any] = {
        "description": description,
        "globs": globs,
        "always_apply": always_apply,
    }
    cursor.validate_options(opts)

    norm_body = normalize_text(raw_body)
    ruleset = CanonicalRuleSet((".rulesync/rules.md",), norm_body, sha256_text(norm_body))
    tcfg = TargetConfig(name="cursor", options=opts)
    rendered = cursor.render(ruleset, tcfg)

    assert rendered.startswith("---\n")
    assert "\r" not in rendered
    assert rendered.endswith("\n")
    assert not rendered.endswith("\n\n")

    if globs is None:
        assert "\nglobs:\n" in rendered
        assert "globs: null" not in rendered

    lines = rendered.split("\n")
    fm_end = find_frontmatter_end_line(lines)
    assert fm_end is not None

    parsed_fm = yaml.safe_load("\n".join(lines[1:fm_end]))
    assert parsed_fm == {
        "description": description,
        "globs": globs,
        "alwaysApply": always_apply,
    }

    parsed_hdr = cursor.parse_managed_header(rendered)
    assert parsed_hdr is not None
    assert parsed_hdr.source_sha256 == ruleset.source_sha256
    assert parsed_hdr.source_label == ".rulesync/rules.md"


# ---------------------------------------------------------------------------
# Property 4: Path Traversal & Path Collision Complete Interception
# ---------------------------------------------------------------------------
_SAFE_SEGMENT = st.from_regex(r"[a-zA-Z0-9_-]{1,12}", fullmatch=True)

_EVIL_PATHS = st.one_of(
    _SAFE_SEGMENT.map(lambda s: f"../{s}.md"),
    _SAFE_SEGMENT.map(lambda s: f"sub/../../{s}.md"),
    _SAFE_SEGMENT.map(lambda s: f"/{s}.md"),
    _SAFE_SEGMENT.map(lambda s: f"C:/{s}.md"),
    _SAFE_SEGMENT.map(lambda s: f"\\\\server\\share\\{s}.md"),
    st.sampled_from([".", "./", "sub/..", "a\nb.md", "a\rb.md", "a\x00b.md", "a\x1fb.md", "   "]),
)


@given(evil_path=_EVIL_PATHS, test_source=st.booleans())
@_PROP_SETTINGS
def test_prop_04a_path_traversal_and_control_chars_always_rejected(evil_path: str, test_source: bool) -> None:
    tmp = Path(tempfile.mkdtemp(prefix="prop04a_"))
    try:
        payload = (
            {"version": 1, "source": evil_path, "targets": {"claude": True}}
            if test_source
            else {"version": 1, "source": "rules.md", "targets": {"claude": {"output": evil_path}}}
        )
        cfg_path = tmp / ".rulesync.yaml"
        cfg_path.write_bytes(yaml.safe_dump(payload).encode("utf-8"))
        with pytest.raises(ConfigError) as exc_info:
            load_config(cfg_path)
        assert exc_info.value.exit_code == ExitCode.CONFIG_ERROR
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@given(
    rel_parts=st.lists(_SAFE_SEGMENT, min_size=1, max_size=3),
    t1=st.sampled_from(list(ADAPTER_REGISTRY)),
    t2=st.sampled_from(list(ADAPTER_REGISTRY)),
    collide_with_source=st.booleans(),
    use_dot_prefix=st.booleans(),
    use_backslash=st.booleans(),
)
@_PROP_SETTINGS
def test_prop_04b_path_collisions_always_rejected(
    rel_parts: list[str],
    t1: str,
    t2: str,
    collide_with_source: bool,
    use_dot_prefix: bool,
    use_backslash: bool,
) -> None:
    base_rel = "/".join(rel_parts) + ".md"
    alias_rel = ("./" if use_dot_prefix else "") + (
        base_rel.replace("/", "\\") if use_backslash else base_rel
    )

    tmp = Path(tempfile.mkdtemp(prefix="prop04b_"))
    try:
        if collide_with_source:
            payload: dict[str, Any] = {
                "version": 1,
                "source": base_rel,
                "targets": {t1: {"enabled": False, "output": alias_rel}},
            }
        else:
            other = t2 if t2 != t1 else ("agents" if t1 != "agents" else "claude")
            payload = {
                "version": 1,
                "source": ".rulesync/source.md",
                "targets": {
                    t1: {"enabled": True, "output": base_rel},
                    other: {"enabled": False, "output": alias_rel},
                },
            }
        cfg_path = tmp / ".rulesync.yaml"
        cfg_path.write_bytes(yaml.safe_dump(payload, sort_keys=False).encode("utf-8"))
        with pytest.raises(ConfigError) as exc_info:
            load_config(cfg_path)
        assert exc_info.value.exit_code == ExitCode.CONFIG_ERROR
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Property 5: Diff Context Indentation & Rich/Bracket Literal Zero-Loss
# ---------------------------------------------------------------------------
_TRICKY_TOKENS = [
    "- unordered item",
    "    indented_code()",
    "[bold]literal[/bold]",
    "[/]",
    "[link](https://example.com/a?b=1)",
    r"\[TODO]",
]


@given(
    prefix_token=st.sampled_from(_TRICKY_TOKENS),
    mid_token=st.sampled_from(_TRICKY_TOKENS),
    old_tail=st.text(
        alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n"),
        min_size=1,
        max_size=40,
    ),
    new_tail=st.text(
        alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n"),
        min_size=1,
        max_size=40,
    ),
)
@_PROP_SETTINGS
def test_prop_05_diff_preserves_context_space_and_literal_brackets(
    prefix_token: str,
    mid_token: str,
    old_tail: str,
    new_tail: str,
) -> None:
    if old_tail == new_tail:
        new_tail = new_tail + "_changed"

    ctx_line_1 = f"- {prefix_token} keep"
    ctx_line_2 = f"  {mid_token} keep"
    old_line = f"- old: {old_tail}"
    new_line = f"- new: {new_tail}"

    tmp = Path(tempfile.mkdtemp(prefix="prop05_"))
    try:
        run_init(tmp / ".rulesync.yaml")
        src = tmp / ".rulesync" / "rules.md"
        src.write_bytes(f"# Header\n{ctx_line_1}\n{ctx_line_2}\n{old_line}\n".encode("utf-8"))
        run_sync(tmp / ".rulesync.yaml", requested_targets=["claude"])

        claude_md = tmp / "CLAUDE.md"
        tampered = claude_md.read_text("utf-8").replace(f"{old_line}\n", f"{new_line}\n", 1)
        claude_md.write_bytes(tampered.encode("utf-8"))

        out_buf = io.StringIO()
        code = run_cli(
            ["check", "-c", str(tmp / ".rulesync.yaml"), "-t", "claude", "--diff", "--no-color"],
            stdout=out_buf,
            stderr=out_buf,
        )
        assert code == 1
        out_lines = out_buf.getvalue().split("\n")

        # Context lines MUST have 6-space block indent + 1-space unified diff context prefix
        assert f"       {ctx_line_1}" in out_lines
        assert f"       {ctx_line_2}" in out_lines
        assert f"      -{old_line}" in out_lines
        assert f"      +{new_line}" in out_lines
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Property 6: Preflight All-or-Nothing Atomicity Across Multi-Target States
# ---------------------------------------------------------------------------
def _workspace_snapshot(root: Path) -> dict[str, tuple[str, bytes]]:
    snap: dict[str, tuple[str, bytes]] = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_dir():
            snap[rel] = ("DIR", b"")
        else:
            snap[rel] = ("FILE", p.read_bytes())
    return snap


@given(
    states=st.dictionaries(
        keys=st.sampled_from(list(ADAPTER_REGISTRY)),
        values=st.sampled_from(["missing", "managed_synced", "managed_stale", "unmanaged", "directory"]),
        min_size=2,
        max_size=7,
    ),
    conflict_target=st.sampled_from(list(ADAPTER_REGISTRY)),
    conflict_kind=st.sampled_from(["unmanaged", "directory"]),
)
@_PROP_SETTINGS
def test_prop_06_preflight_all_or_nothing_atomicity(
    states: dict[str, str],
    conflict_target: str,
    conflict_kind: str,
) -> None:
    states = dict(states)
    states[conflict_target] = conflict_kind

    tmp = Path(tempfile.mkdtemp(prefix="prop06_"))
    try:
        (tmp / ".rulesync").mkdir()
        src_file = tmp / ".rulesync" / "rules.md"
        src_body = "# Canonical Rules\n- Stay atomic.\n"
        src_file.write_bytes(src_body.encode("utf-8"))
        ruleset = CanonicalRuleSet((".rulesync/rules.md",), src_body, sha256_text(src_body))

        cfg_payload = {
            "version": 1,
            "source": ".rulesync/rules.md",
            "targets": {name: True for name in states},
        }
        cfg_path = tmp / ".rulesync.yaml"
        cfg_path.write_bytes(yaml.safe_dump(cfg_payload, sort_keys=False).encode("utf-8"))

        for name, state in states.items():
            spec = get_adapter(name)
            out_path = tmp / spec.default_output
            if state == "missing":
                continue
            if state == "directory":
                out_path.mkdir(parents=True, exist_ok=True)
                (out_path / "keep.txt").write_bytes(b"precious\n")
            elif state == "unmanaged":
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(f"# Handwritten {name}\n".encode("utf-8"))
            elif state == "managed_synced":
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(spec.render(ruleset, TargetConfig(name=name)).encode("utf-8"))
            elif state == "managed_stale":
                out_path.parent.mkdir(parents=True, exist_ok=True)
                stale_rs = CanonicalRuleSet((".rulesync/rules.md",), "# Old\n", sha256_text("# Old\n"))
                out_path.write_bytes(spec.render(stale_rs, TargetConfig(name=name)).encode("utf-8"))

        before_snap = _workspace_snapshot(tmp)
        force_flag = conflict_kind == "directory"
        rep = run_sync(cfg_path, force=force_flag)

        assert rep.blocked is True
        after_snap = _workspace_snapshot(tmp)
        assert after_snap == before_snap
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Property 7 (Dark Zones B & D): Header Escaping & Algebraic Import Round-Trip
# ---------------------------------------------------------------------------
@given(
    raw_label=st.text(
        alphabet=st.characters(blacklist_categories=("Cs",), blacklist_characters="\x00"),
        min_size=1,
        max_size=60,
    ).filter(lambda s: normalize_posix_label(s) != ""),
)
@_PROP_SETTINGS
def test_prop_07a_dark_zone_b_managed_header_arbitrary_source_label_roundtrip(
    raw_label: str,
) -> None:
    digest = "f" * 64
    header = format_managed_header(raw_label, digest)
    assert "\n" not in header and "\r" not in header
    # Must contain strictly one closing '-->' at the very end of the HTML comment
    assert header.count("-->") == 1 and header.endswith("-->")

    parsed = parse_first_line_header(header)
    assert parsed is not None
    assert parsed.source_label == normalize_posix_label(raw_label)
    assert parsed.source_sha256 == digest


@given(
    raw_body=st.text(max_size=150),
    target_name=st.sampled_from(list(ADAPTER_REGISTRY)),
)
@_PROP_SETTINGS
def test_prop_07b_dark_zone_d_render_then_extract_imported_body_is_identity(
    raw_body: str,
    target_name: str,
) -> None:
    spec = get_adapter(target_name)
    canonical = normalize_text(raw_body)
    ruleset = CanonicalRuleSet((".rulesync/rules.md",), canonical, sha256_text(canonical))
    rendered = spec.render(ruleset, TargetConfig(name=target_name))

    assert rendered.endswith("\n")
    assert not rendered.endswith("\n\n")

    restored = extract_imported_body(rendered, strip_frontmatter=spec.frontmatter)
    assert restored == canonical


# ---------------------------------------------------------------------------
# Explicit Red-Team Counterexample Regressions (Dark Zones A, B, D, E, F)
# ---------------------------------------------------------------------------
def test_counterexample_a1_a2_symlink_config_and_outside_import_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dark Zone A1 & A2: Symlinked .rulesync.yaml and --from traversal/symlink must fail with exit 2."""
    outside = tmp_path / "outside_secret.md"
    outside.write_bytes(b"# SECRET\n")

    repo = tmp_path / "repo"
    repo.mkdir()

    # A2a: --from ../outside_secret.md escaping project_root
    with pytest.raises(ConfigError, match="escapes project root"):
        run_init(repo / ".rulesync.yaml", from_path=Path("../outside_secret.md"))

    # A2b: --from absolute external path escaping project_root
    with pytest.raises(ConfigError, match="escapes project root"):
        run_init(repo / ".rulesync.yaml", from_path=outside)

    # A1 & A2c: symlinked config file and symlinked parent directory in --from
    cfg_file = repo / ".rulesync.yaml"
    cfg_file.write_bytes(b"version: 1\nsource: .rulesync/rules.md\ntargets:\n  claude: true\n")
    linked_sub = repo / "linked_sub"
    linked_sub.mkdir()
    (linked_sub / "CLAUDE.md").write_bytes(b"# Rules\n")

    orig_is_symlink = Path.is_symlink

    def _mock_cfg_symlink(self: Path) -> bool:
        if os.path.normcase(str(self)) == os.path.normcase(str(cfg_file)):
            return True
        return orig_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", _mock_cfg_symlink)
    with pytest.raises(ConfigError, match="symbolic link"):
        load_config(cfg_file)

    def _mock_parent_symlink(self: Path) -> bool:
        if os.path.normcase(str(self)) == os.path.normcase(str(linked_sub)):
            return True
        return orig_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", _mock_parent_symlink)
    with pytest.raises(ConfigError, match="parent path 'linked_sub' is a symbolic link"):
        run_init(repo / "other.yaml", from_path=Path("linked_sub/CLAUDE.md"))


def test_counterexample_a3_source_file_and_parent_symlink_blocked_with_exit_2(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Dark Zone A3: Symlinked source file (.rulesync/rules.md) or parent (.rulesync) raises ConfigError (exit 2)."""
    outside = tmp_path / "outside_rules.md"
    outside.write_bytes(b"# External rules\n")

    repo = tmp_path / "repo_src"
    repo.mkdir()
    rules_dir = repo / ".rulesync"
    rules_dir.mkdir()
    src_file = rules_dir / "rules.md"
    src_file.write_bytes(b"# Placeholder\n")
    cfg_file = repo / ".rulesync.yaml"
    cfg_file.write_bytes(b"version: 1\nsource: .rulesync/rules.md\ntargets:\n  claude: true\n")

    orig_is_symlink = Path.is_symlink

    # Case 1: .rulesync/rules.md leaf is a symbolic link -> ConfigError (exit 2)
    def _mock_leaf_src_symlink(self: Path) -> bool:
        if os.path.normcase(str(self)) == os.path.normcase(str(src_file)):
            return True
        return orig_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", _mock_leaf_src_symlink)
    for engine_fn in (run_sync, run_check):
        with pytest.raises(
            ConfigError, match="Unsafe source path '.rulesync/rules.md': target path is a symbolic link"
        ) as exc_info:
            engine_fn(cfg_file)
        assert exc_info.value.exit_code == ExitCode.CONFIG_ERROR

    # Case 2: .rulesync parent directory is a symbolic link -> ConfigError (exit 2)
    def _mock_dir_src_symlink(self: Path) -> bool:
        if os.path.normcase(str(self)) == os.path.normcase(str(rules_dir)):
            return True
        return orig_is_symlink(self)

    monkeypatch.setattr(Path, "is_symlink", _mock_dir_src_symlink)
    for engine_fn in (run_sync, run_check):
        with pytest.raises(
            ConfigError,
            match="Unsafe source path '.rulesync/rules.md': parent path '.rulesync' is a symbolic link",
        ) as exc_info:
            engine_fn(cfg_file)
        assert exc_info.value.exit_code == ExitCode.CONFIG_ERROR


def test_counterexample_d3b_markdown_horizontal_rules_not_eaten_as_frontmatter() -> None:
    """Dark Zone D3b: Unmanaged file starting with CommonMark '---' HR must not lose Section 1."""
    doc = "---\n\n# Section 1\n\n---\n\n# Section 2\n"
    assert extract_imported_body(doc, strip_frontmatter=True) == doc


def test_counterexample_e_and_f_surrogates_and_duplicate_yaml_keys_rejected(
    tmp_project: Path,
) -> None:
    """Dark Zone E & F: UTF-16 surrogates in cursor options and duplicate YAML keys raise ConfigError."""
    cursor = get_adapter("cursor")
    with pytest.raises(ConfigError, match="must be a string"):
        cursor.validate_options({"description": "bad \ud800 surrogate"})

    dup_cfg = tmp_project / ".rulesync.yaml"
    dup_cfg.write_bytes(
        b"version: 1\nsource: .rulesync/rules.md\ntargets:\n  claude: true\n  claude: false\n"
    )
    with pytest.raises(ConfigError, match="duplicate key"):
        load_config(dup_cfg)
