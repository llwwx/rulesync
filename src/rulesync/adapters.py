"""Data-driven target specs, UTF-8/LF normalization, managed markers, and YAML frontmatter."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from rulesync import ConfigError

MANAGED_SCHEMA_VERSION = 1
DEFAULT_CURSOR_DESCRIPTION = "Project coding standards and rules managed by rulesync"
_ALLOWED_CURSOR_OPTIONS = frozenset({"description", "globs", "always_apply"})
_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")
_YAML_DQ_SPECIAL_RE = re.compile(r'[\x00-\x1f"\\\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]')
_HEADER_ESCAPE_RE = re.compile(r"[\x00-\x1f%|>\x7f\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]")
_PCT_RUN_RE = re.compile(r"(?:%[0-9A-Fa-f]{2})+")
_YAML_SIMPLE_ESC = {'"': '\\"', "\\": "\\\\", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
MANAGED_HEADER_RE = re.compile(
    r"^<!--[ ]*rulesync:managed:v(?P<version>\d+)[ ]*"
    r"\|[ ]*source:[ ]*(?P<source>[^|\r\n]+?)[ ]*"
    r"\|[ ]*sha256:[ ]*(?P<sha256>[0-9a-f]{64})[ ]*"
    r"\|[ ]*DO NOT EDIT[ ]*-->$"
)


@dataclass(frozen=True, slots=True)
class CanonicalRuleSet:
    source_paths: tuple[str, ...]
    body: str
    source_sha256: str

    @property
    def primary_source_label(self) -> str:
        return ", ".join(self.source_paths)


@dataclass(frozen=True, slots=True)
class TargetConfig:
    name: str
    enabled: bool = True
    output: str | None = None
    options: dict[str, Any] = field(default_factory=dict)
    resolved_output: Path | None = None
    output_rel_posix: str = ""


@dataclass(frozen=True, slots=True)
class ManagedHeader:
    schema_version: int
    source_label: str
    source_sha256: str


def decode_utf8_bytes(data: bytes, label: str) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ConfigError(f"File '{label}' is not valid UTF-8: {exc}") from exc


def try_decode_utf8(data: bytes) -> str | None:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def normalize_text(raw: str) -> str:
    text = raw.removeprefix("\ufeff")
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    stripped = text.rstrip("\n")
    return f"{stripped}\n" if stripped else "\n"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def normalize_posix_label(path_or_label: str | Path) -> str:
    raw = path_or_label if isinstance(path_or_label, str) else str(path_or_label)
    if "\\" not in raw and "//" not in raw and not raw.endswith("/") and not raw.startswith("./"):
        return raw if raw else "."
    from pathlib import PurePosixPath

    return PurePosixPath(raw.replace("\\", "/")).as_posix()


def _pct_encode_char(match: re.Match[str]) -> str:
    return "".join(f"%{b:02X}" for b in match.group(0).encode("utf-8"))


def _pct_decode(value: str) -> str:
    if "%" not in value:
        return value
    return _PCT_RUN_RE.sub(
        lambda m: bytes.fromhex(m.group(0).replace("%", "")).decode("utf-8", "replace"),
        value,
    )


def format_managed_header(source_label: str | Path, source_sha256: str) -> str:
    posix = normalize_posix_label(source_label)
    if not posix:
        raise ConfigError("Managed header source label cannot be empty.")
    enc = posix if _HEADER_ESCAPE_RE.search(posix) is None else _HEADER_ESCAPE_RE.sub(_pct_encode_char, posix)
    if enc.startswith(" "):
        enc = "%20" + enc[1:]
    if enc.endswith(" "):
        enc = enc[:-1] + "%20"
    return f"<!-- rulesync:managed:v{MANAGED_SCHEMA_VERSION} | source: {enc} | sha256: {source_sha256} | DO NOT EDIT -->"


def _match_header_line(line: str) -> ManagedHeader | None:
    match = MANAGED_HEADER_RE.match(line)
    if match is None or match.group("version").lstrip("0") != str(MANAGED_SCHEMA_VERSION):
        return None
    return ManagedHeader(MANAGED_SCHEMA_VERSION, _pct_decode(match.group("source")), match.group("sha256"))


def parse_first_line_header(raw_text: str) -> ManagedHeader | None:
    text = raw_text.removeprefix("\ufeff")
    if not text:
        return None
    nl_pos = text.find("\n")
    first = text[:nl_pos] if nl_pos != -1 else text
    cr_pos = first.find("\r")
    return _match_header_line(first[:cr_pos] if cr_pos != -1 else first)


def find_frontmatter_end_line(lines: Sequence[str]) -> int | None:
    if len(lines) >= 2 and lines[0] == "---":
        for idx in range(1, len(lines)):
            if lines[idx] == "---":
                return idx
    return None


def parse_after_frontmatter_header(raw_text: str) -> ManagedHeader | None:
    text = raw_text.removeprefix("\ufeff")
    if not text.startswith("---"):
        return None
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    end_idx = find_frontmatter_end_line(lines)
    if end_idx is None or end_idx + 1 >= len(lines):
        return None
    return _match_header_line(lines[end_idx + 1])


def _is_yaml_mapping(block: str) -> bool:
    if not block.strip():
        return True
    try:
        return isinstance(yaml.safe_load(block), dict)
    except yaml.YAMLError:
        return False


def extract_imported_body(raw_text: str, *, strip_frontmatter: bool = False) -> str:
    lines = raw_text.removeprefix("\ufeff").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    fm_end = find_frontmatter_end_line(lines)
    if fm_end is not None:
        managed_fm = fm_end + 1 < len(lines) and _match_header_line(lines[fm_end + 1]) is not None
        if managed_fm or (strip_frontmatter and _is_yaml_mapping("\n".join(lines[1:fm_end]))):
            lines = lines[fm_end + 1 :]
    if lines and _match_header_line(lines[0]) is not None:
        lines = lines[1:]
        if lines and lines[0] == "":
            lines = lines[1:]
    return normalize_text("\n".join(lines))


def _escape_yaml_char(match: re.Match[str]) -> str:
    ch = match.group(0)
    if ch in _YAML_SIMPLE_ESC:
        return _YAML_SIMPLE_ESC[ch]
    cp = ord(ch)
    return f"\\x{cp:02x}" if cp <= 0xFF else f"\\u{cp:04x}"


def yaml_double_quote(value: str) -> str:
    if _YAML_DQ_SPECIAL_RE.search(value) is None:
        return f'"{value}"'
    return f'"{_YAML_DQ_SPECIAL_RE.sub(_escape_yaml_char, value)}"'


def validate_cursor_options(options: dict[str, Any]) -> None:
    unknown = set(options) - _ALLOWED_CURSOR_OPTIONS
    if unknown:
        names = ", ".join(sorted(str(k) for k in unknown))
        raise ConfigError(
            f"Unknown option(s) for target 'cursor': {names}. "
            "Allowed options: always_apply, description, globs."
        )
    if "description" in options:
        desc = options["description"]
        if not isinstance(desc, str) or _SURROGATE_RE.search(desc):
            raise ConfigError("Invalid option 'description' for target 'cursor': must be a string.")
    if "globs" in options:
        globs = options["globs"]
        valid = (
            globs is None
            or (isinstance(globs, str) and not _SURROGATE_RE.search(globs))
            or (
                isinstance(globs, list)
                and all(isinstance(g, str) and not _SURROGATE_RE.search(g) for g in globs)
            )
        )
        if not valid:
            raise ConfigError(
                "Invalid option 'globs' for target 'cursor': must be null, a string, or a list of strings."
            )
    if "always_apply" in options and not isinstance(options["always_apply"], bool):
        raise ConfigError("Invalid option 'always_apply' for target 'cursor': must be a boolean.")


def serialize_cursor_frontmatter(options: dict[str, Any]) -> str:
    desc = yaml_double_quote(options.get("description", DEFAULT_CURSOR_DESCRIPTION))
    globs = options.get("globs", None)
    if globs is None:
        globs_str = "globs:"
    elif isinstance(globs, str):
        globs_str = f"globs: {yaml_double_quote(globs)}"
    elif not globs:
        globs_str = "globs: []"
    else:
        globs_str = "globs:\n" + "\n".join(f"  - {yaml_double_quote(g)}" for g in globs)
    always = "true" if options.get("always_apply", True) else "false"
    return f"---\ndescription: {desc}\n{globs_str}\nalwaysApply: {always}\n---\n"


@dataclass(frozen=True, slots=True)
class TargetSpec:
    name: str
    default_output: str
    description: str
    frontmatter: bool = False

    def effective_output_rel(self, target_cfg: TargetConfig) -> str:
        return target_cfg.output if target_cfg.output is not None else self.default_output

    def validate_options(self, options: dict[str, Any]) -> None:
        if self.frontmatter:
            validate_cursor_options(options)
        elif options:
            names = ", ".join(sorted(str(k) for k in options))
            raise ConfigError(f"Target '{self.name}' does not accept options (got: {names}).")

    def render(self, ruleset: CanonicalRuleSet, target_cfg: TargetConfig) -> str:
        header = format_managed_header(ruleset.primary_source_label, ruleset.source_sha256)
        body = ruleset.body
        if "\r" in body or not body.endswith("\n") or body.startswith("\ufeff") or body.endswith("\n\n"):
            body = normalize_text(body)
        tail = "\n" if body == "\n" else f"\n\n{body}"
        prefix = serialize_cursor_frontmatter(target_cfg.options) if self.frontmatter else ""
        return f"{prefix}{header}{tail}"

    def parse_managed_header(self, raw_text: str) -> ManagedHeader | None:
        return (
            parse_after_frontmatter_header(raw_text)
            if self.frontmatter
            else parse_first_line_header(raw_text)
        )

    def managed_edit_reason(
        self,
        decoded: str,
        header: ManagedHeader,
        ruleset: CanonicalRuleSet,
        target_cfg: TargetConfig,
    ) -> str:
        """Explain changes beyond a source refresh and simple line-ending repairs.

        Compare the existing body against its own generation marker first. A new
        source digest alone cannot tell whether someone also edited that target.
        """
        body = extract_imported_body(decoded)
        if sha256_text(body) != header.source_sha256:
            return "target modified locally or marker digest changed"
        if header.source_label != ruleset.primary_source_label:
            return "source path differs from the managed marker"

        # The v1 digest covers only the source body. Rebuild the previous file
        # with today's options and require the rest of the wrapper to agree.
        previous = CanonicalRuleSet(ruleset.source_paths, body, header.source_sha256)
        normalized = decoded.replace("\r\n", "\n").replace("\r", "\n")
        if normalized != self.render(previous, target_cfg):
            if self.frontmatter:
                return "Cursor frontmatter, target options or managed layout changed"
            return "managed marker or document layout changed"
        return ""


ADAPTER_REGISTRY: dict[str, TargetSpec] = {
    spec.name: spec
    for spec in (
        TargetSpec("agents", "AGENTS.md", "Universal AGENTS.md (Codex / OpenAI / Amp)"),
        TargetSpec("claude", "CLAUDE.md", "Anthropic Claude Code instructions (CLAUDE.md)"),
        TargetSpec("gemini", "GEMINI.md", "Google Gemini CLI / Code Assist instructions (GEMINI.md)"),
        TargetSpec("copilot", ".github/copilot-instructions.md", "GitHub Copilot instructions"),
        TargetSpec("cursor-legacy", ".cursorrules", "Cursor legacy root rules (.cursorrules)"),
        TargetSpec("windsurf", ".windsurfrules", "Windsurf project rules (.windsurfrules)"),
        TargetSpec("cursor", ".cursor/rules/project.mdc", "Cursor modern .mdc rules", frontmatter=True),
    )
}


def get_adapter(name: str) -> TargetSpec:
    spec = ADAPTER_REGISTRY.get(name)
    if spec is None:
        raise ConfigError(
            f"Unknown target adapter '{name}'. Available adapters: {', '.join(ADAPTER_REGISTRY)}."
        )
    return spec


def list_adapter_names() -> tuple[str, ...]:
    return tuple(ADAPTER_REGISTRY)
