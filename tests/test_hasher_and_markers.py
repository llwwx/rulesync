"""Unit tests for UTF-8/LF normalization, SHA-256 hashing, and anchored marker detection."""

from __future__ import annotations

from pathlib import Path

import pytest

from rulesync import ConfigError
from rulesync.adapters import (
    decode_utf8_bytes,
    extract_imported_body,
    format_managed_header,
    normalize_text,
    parse_after_frontmatter_header,
    parse_first_line_header,
    sha256_text,
)


def test_tc_hash_01_newline_and_bom_normalization_consistency() -> None:
    """TC-HASH-01: LF, CRLF, CR, and UTF-8 BOM inputs normalize to identical text and SHA-256."""
    lf_bytes = "# Rules\n\n- Item 1\n- Item 2\n".encode("utf-8")
    crlf_bytes = "# Rules\r\n\r\n- Item 1\r\n- Item 2\r\n\r\n".encode("utf-8")
    cr_bytes = "# Rules\r\r- Item 1\r- Item 2".encode("utf-8")
    bom_crlf_bytes = b"\xef\xbb\xbf" + crlf_bytes

    norm_lf = normalize_text(decode_utf8_bytes(lf_bytes, "lf.md"))
    norm_crlf = normalize_text(decode_utf8_bytes(crlf_bytes, "crlf.md"))
    norm_cr = normalize_text(decode_utf8_bytes(cr_bytes, "cr.md"))
    norm_bom = normalize_text(decode_utf8_bytes(bom_crlf_bytes, "bom.md"))

    assert norm_lf == "# Rules\n\n- Item 1\n- Item 2\n"
    assert norm_lf == norm_crlf == norm_cr == norm_bom
    assert (
        sha256_text(norm_lf)
        == sha256_text(norm_crlf)
        == sha256_text(norm_cr)
        == sha256_text(norm_bom)
    )


def test_tc_hash_02_windows_backslash_path_normalized_to_posix() -> None:
    """TC-HASH-02: Windows-style backslash path always serializes as POSIX forward slashes."""
    digest = "a" * 64
    header_line = format_managed_header(Path(".rulesync\\rules.md"), digest)
    assert "source: .rulesync/rules.md" in header_line
    assert "\\" not in header_line

    parsed = parse_first_line_header(header_line)
    assert parsed is not None
    assert parsed.source_label == ".rulesync/rules.md"
    assert parsed.source_sha256 == digest
    assert parsed.schema_version == 1


def test_tc_mark_01_anchored_line_1_vs_body_false_positive_guard() -> None:
    """TC-MARK-01: Marker on line 1 is recognized; marker embedded in body line 10 returns None."""
    digest = "b" * 64
    marker = format_managed_header(".rulesync/rules.md", digest)

    managed_doc = f"{marker}\n\n# Project Rules\n- Follow TDD.\n"
    parsed = parse_first_line_header(managed_doc)
    assert parsed is not None
    assert parsed.source_sha256 == digest

    handwritten_lines = [f"Line {i}" for i in range(1, 10)]
    handwritten_lines.append(marker)
    handwritten_lines.append("More handwritten documentation explaining rulesync markers.")
    handwritten_doc = "\n".join(handwritten_lines) + "\n"

    assert parse_first_line_header(handwritten_doc) is None


def test_tc_mark_02_frontmatter_anchored_marker_and_malformed_frontmatter() -> None:
    """TC-MARK-02: .mdc marker must appear immediately after closing '---' of frontmatter."""
    digest = "c" * 64
    marker = format_managed_header(".rulesync/rules.md", digest)

    valid_mdc = (
        "---\n"
        "description: Demo\n"
        "globs:\n"
        "alwaysApply: true\n"
        "---\n"
        f"{marker}\n\n"
        "# Body\n"
    )
    parsed = parse_after_frontmatter_header(valid_mdc)
    assert parsed is not None
    assert parsed.source_sha256 == digest

    # Unclosed YAML frontmatter must return None
    unclosed_mdc = f"---\ndescription: Broken\n{marker}\n# Body\n"
    assert parse_after_frontmatter_header(unclosed_mdc) is None

    # Handwritten .mdc mentioning a marker later in the body must return None
    handwritten_mdc = (
        "---\n"
        "description: Handwritten rule\n"
        "alwaysApply: true\n"
        "---\n"
        "# Handwritten Title\n\n"
        f"{marker}\n"
    )
    assert parse_after_frontmatter_header(handwritten_mdc) is None


def test_decode_invalid_utf8_raises_config_error() -> None:
    with pytest.raises(ConfigError, match="not valid UTF-8"):
        decode_utf8_bytes(b"\xff\xfe\xfa\xfb", "corrupt.md")


def test_extract_imported_body_strips_mdc_frontmatter_and_managed_header() -> None:
    digest = "d" * 64
    marker = format_managed_header(".rulesync/rules.md", digest)
    mdc_content = (
        "---\r\n"
        "description: Existing Cursor Rule\r\n"
        "alwaysApply: true\r\n"
        "---\r\n"
        f"{marker}\r\n\r\n"
        "# Core Guidelines\r\n- Keep functions pure.\r\n"
    )
    cleaned = extract_imported_body(mdc_content, strip_frontmatter=True)
    assert cleaned == "# Core Guidelines\n- Keep functions pure.\n"
