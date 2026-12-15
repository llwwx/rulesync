"""rulesync: Multi-AI coding tool rule synchronizer."""

from __future__ import annotations

from enum import IntEnum

__version__ = "0.1.0"


class ExitCode(IntEnum):
    """Semantic CLI exit codes."""

    OK = 0
    CONFLICT_OR_DRIFT = 1
    CONFIG_ERROR = 2


class RulesyncError(Exception):
    """Base exception for expected rulesync domain errors."""

    exit_code: ExitCode = ExitCode.CONFLICT_OR_DRIFT


class ConfigError(RulesyncError):
    """Raised on configuration, schema, target selection, or path boundary errors."""

    exit_code: ExitCode = ExitCode.CONFIG_ERROR


class ConflictError(RulesyncError):
    """Raised when execution is blocked by unmanaged files or unsafe filesystem paths."""

    exit_code: ExitCode = ExitCode.CONFLICT_OR_DRIFT
