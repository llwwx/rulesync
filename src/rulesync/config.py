"""Configuration loading, duplicate-key YAML validation, path bounds, and collision checks."""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from rulesync import ConfigError
from rulesync.adapters import TargetConfig, decode_utf8_bytes, get_adapter

SUPPORTED_CONFIG_VERSION = 1
_ALLOWED_TOP_KEYS = frozenset({"version", "source", "targets"})
_ALLOWED_TARGET_KEYS = frozenset({"enabled", "output", "options"})
_STD_PATH_IS_SYMLINK = Path.is_symlink
_BaseSafeLoader: type[Any] = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


class UniqueSafeLoader(_BaseSafeLoader):  # type: ignore[misc]
    """Safe YAML loader rejecting duplicate mapping keys."""


def _construct_unique_mapping(loader: Any, node: yaml.MappingNode, deep: bool = False) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping", node.start_mark, "found unhashable key", key_node.start_mark
            ) from exc
        if duplicate:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


UniqueSafeLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


@dataclass(frozen=True, slots=True)
class WorkspaceConfig:
    version: int
    project_root: Path
    config_path: Path
    source_rel_posix: str
    source_path: Path
    targets: dict[str, TargetConfig]


def is_symlink_stat(path_or_str: Path | str, st: os.stat_result) -> bool:
    if Path.is_symlink is not _STD_PATH_IS_SYMLINK:
        p = path_or_str if isinstance(path_or_str, Path) else Path(path_or_str)
        return p.is_symlink()
    return stat.S_ISLNK(st.st_mode) or getattr(st, "st_reparse_tag", 0) != 0


def resolve_within_root(project_root: Path, raw_rel: Any, field_name: str) -> tuple[Path, str]:
    if not isinstance(raw_rel, str) or not raw_rel.strip():
        raise ConfigError(f"Configuration field '{field_name}' must be a non-empty path string.")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in raw_rel):
        raise ConfigError(f"Configuration field '{field_name}' contains invalid control character.")
    if raw_rel.startswith(("/", "\\")) or (len(raw_rel) >= 2 and raw_rel[0].isalpha() and raw_rel[1] == ":"):
        raise ConfigError(
            f"Path '{raw_rel}' in '{field_name}' must be relative to project root '{project_root}'."
        )

    root_str = os.path.abspath(str(project_root))
    cand_str = os.path.abspath(os.path.join(root_str, raw_rel.replace("\\", "/")))
    root_nc = os.path.normcase(root_str)
    root_prefix = root_nc if root_nc.endswith(os.sep) else root_nc + os.sep
    if not os.path.normcase(cand_str).startswith(root_prefix):
        raise ConfigError(f"Path '{raw_rel}' in '{field_name}' escapes project root '{project_root}'.")

    rel_slice = cand_str[len(root_prefix) :]
    return Path(cand_str), rel_slice.replace("\\", "/")


def _collision_key(path: Path) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _nested_path_collision(first: str, second: str) -> bool:
    return first.startswith(second + os.sep) or second.startswith(first + os.sep)


def _parse_target_entry(project_root: Path, name: str, raw_entry: Any) -> TargetConfig:
    spec = get_adapter(name)
    entry = {"enabled": raw_entry} if isinstance(raw_entry, bool) else raw_entry
    if not isinstance(entry, dict):
        raise ConfigError(
            f"Invalid configuration for target '{name}': expected a boolean or a mapping object."
        )

    unknown = set(entry) - _ALLOWED_TARGET_KEYS
    if unknown:
        raise ConfigError(f"Unknown field(s) in 'targets.{name}': {', '.join(sorted(map(str, unknown)))}.")

    enabled = entry.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ConfigError(f"Field 'targets.{name}.enabled' must be a boolean.")

    output = entry.get("output", None)
    if output is not None and (not isinstance(output, str) or not output.strip()):
        raise ConfigError(f"Field 'targets.{name}.output' must be a non-empty string.")

    raw_opts = entry.get("options", None)
    if raw_opts is None:
        options: dict[str, Any] = {}
    elif isinstance(raw_opts, dict) and all(isinstance(k, str) for k in raw_opts):
        options = dict(raw_opts)
    else:
        raise ConfigError(f"Field 'targets.{name}.options' must be a string-keyed mapping.")

    spec.validate_options(options)
    eff_rel = output if output is not None else spec.default_output
    out_path, out_rel_posix = resolve_within_root(project_root, eff_rel, f"targets.{name}.output")
    return TargetConfig(name, enabled, output, options, out_path, out_rel_posix)


def load_config(config_path: Path) -> WorkspaceConfig:
    lexical_str = os.path.abspath(os.fspath(config_path))
    try:
        cfg_st = os.lstat(lexical_str)
    except FileNotFoundError as exc:
        raise ConfigError(
            f"Configuration file not found: '{lexical_str}'. Run 'rulesync init' to create one."
        ) from exc
    except OSError as exc:
        raise ConfigError(f"Failed to inspect configuration file '{lexical_str}': {exc}") from exc

    if is_symlink_stat(lexical_str, cfg_st):
        raise ConfigError(f"Configuration path '{config_path}' is a symbolic link; refusing to load.")
    if stat.S_ISDIR(cfg_st.st_mode):
        raise ConfigError(f"Configuration path is a directory: '{lexical_str}'.")
    if not stat.S_ISREG(cfg_st.st_mode):
        raise ConfigError(f"Configuration path is not a regular file: '{lexical_str}'.")

    cfg_dir, cfg_name = os.path.split(lexical_str)
    root_real_str = os.path.realpath(cfg_dir)
    project_root = Path(root_real_str)
    resolved_cfg_str = os.path.join(root_real_str, cfg_name)
    resolved_cfg = Path(resolved_cfg_str)
    with open(resolved_cfg_str, "rb") as fh:
        raw_cfg_bytes = fh.read()
    yaml_text = decode_utf8_bytes(raw_cfg_bytes, resolved_cfg_str)
    try:
        data = yaml.load(yaml_text, Loader=UniqueSafeLoader)
    except yaml.YAMLError as exc:
        raise ConfigError(f"Invalid YAML syntax in '{resolved_cfg.name}': {exc}") from exc

    if not isinstance(data, dict):
        raise ConfigError(
            f"Invalid configuration in '{resolved_cfg.name}': top-level YAML must be a mapping."
        )
    unknown_top = set(data) - _ALLOWED_TOP_KEYS
    if unknown_top:
        raise ConfigError(
            f"Unknown top-level field(s) in '{resolved_cfg.name}': {', '.join(sorted(map(str, unknown_top)))}."
        )
    for req in ("version", "source", "targets"):
        if req not in data:
            raise ConfigError(f"Missing required field '{req}' in '{resolved_cfg.name}'.")
    if type(data["version"]) is not int or data["version"] != SUPPORTED_CONFIG_VERSION:
        raise ConfigError(f"Unsupported configuration 'version': {data['version']!r} (expected 1).")

    source_path, source_rel_posix = resolve_within_root(project_root, data["source"], "source")
    cfg_key, src_key = _collision_key(resolved_cfg), _collision_key(source_path)
    if src_key == cfg_key:
        raise ConfigError(f"Source path '{source_rel_posix}' cannot be the same as '{resolved_cfg.name}'.")

    raw_targets = data["targets"]
    if not isinstance(raw_targets, dict) or not raw_targets:
        raise ConfigError(f"Field 'targets' in '{resolved_cfg.name}' must be a non-empty mapping.")

    targets: dict[str, TargetConfig] = {}
    seen_outputs: dict[str, tuple[str, str]] = {}
    for raw_name, raw_entry in raw_targets.items():
        if not isinstance(raw_name, str):
            raise ConfigError("All target names under 'targets' must be strings.")
        tcfg = _parse_target_entry(project_root, raw_name, raw_entry)
        assert tcfg.resolved_output is not None
        out_rel, out_key = tcfg.output_rel_posix, _collision_key(tcfg.resolved_output)
        if out_key == src_key or _nested_path_collision(out_key, src_key):
            raise ConfigError(
                f"Path collision: target '{raw_name}' output '{out_rel}' collides with source file '{source_rel_posix}'."
            )
        if out_key == cfg_key or _nested_path_collision(out_key, cfg_key):
            raise ConfigError(
                f"Path collision: target '{raw_name}' output '{out_rel}' collides with configuration file '{resolved_cfg.name}'."
            )
        if out_key in seen_outputs:
            prev_t, prev_r = seen_outputs[out_key]
            raise ConfigError(
                f"Duplicate target output path: targets '{prev_t}' ('{prev_r}') and '{raw_name}' ('{out_rel}') resolve to the same file."
            )
        for old_key, (prev_t, prev_r) in seen_outputs.items():
            if _nested_path_collision(out_key, old_key):
                raise ConfigError(
                    f"Target output path collision: '{prev_t}' ('{prev_r}') and '{raw_name}' ('{out_rel}') require a file to also be a directory."
                )
        seen_outputs[out_key] = (raw_name, out_rel)
        targets[raw_name] = tcfg

    return WorkspaceConfig(
        SUPPORTED_CONFIG_VERSION, project_root, resolved_cfg, source_rel_posix, source_path, targets
    )
