"""Zero-dependency stdlib argparse CLI and native ANSI/NO_COLOR stream renderer."""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING, Any, TextIO

from rulesync import ExitCode, RulesyncError, __version__

if TYPE_CHECKING:
    import argparse
    from collections.abc import Sequence
    from pathlib import Path

DEFAULT_CONFIG_FILENAME = ".rulesync.yaml"
DEFAULT_SOURCE_REL = ".rulesync/rules.md"

_STATUS_ANSI: dict[str, str] = {
    "CREATED": "32",
    "WOULD CREATE": "32",
    "OK": "32",
    "REMOVED": "32",
    "UPDATED": "36",
    "WOULD UPDATE": "36",
    "WOULD REMOVE": "36",
    "OVERWRITTEN": "33",
    "WOULD OVERWRITE": "33",
    "SKIPPED": "33",
    "DRIFT": "1;33",
    "UNCHANGED": "2",
    "ABSENT": "2",
    "CONFLICT": "1;31",
    "MISSING": "1;31",
    "UNMANAGED": "1;31",
}


def _use_ansi(stream: TextIO, no_color: bool) -> bool:
    if no_color or "NO_COLOR" in os.environ or os.environ.get("TERM") == "dumb":
        return False
    return bool(getattr(stream, "isatty", lambda: False)())


def _style(text: str, ansi_code: str, enabled: bool) -> str:
    return f"\x1b[{ansi_code}m{text}\x1b[0m" if enabled and ansi_code else text


def _write_row(
    out: TextIO, status: str, pad: int, target: str, rel_path: str, note: str, color: bool
) -> None:
    badge = _style(f"{status:<{pad}}", _STATUS_ANSI[status], color)
    suffix = f"  ({note})" if note else ""
    out.write(f"  {badge} {target:<14} {rel_path}{suffix}\n")


def build_parser() -> argparse.ArgumentParser:
    import argparse
    from pathlib import Path

    class _CapUsageFormatter(argparse.HelpFormatter):
        def add_usage(self, usage: str | None, actions: Any, groups: Any, prefix: str | None = None) -> None:
            super().add_usage(usage, actions, groups, "Usage: " if prefix is None else prefix)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "-c", "--config", dest="sub_config", type=Path, default=None, help="Path to .rulesync.yaml."
    )
    common.add_argument(
        "--no-color", dest="sub_no_color", action="store_true", default=False, help="Disable ANSI color."
    )

    parser = argparse.ArgumentParser(
        prog="rulesync",
        description="Sync and verify AI coding tool rule files from a Single Source of Truth.",
        formatter_class=_CapUsageFormatter,
    )
    parser.add_argument("-V", "--version", action="store_true", help="Show the rulesync version and exit.")
    parser.add_argument(
        "-c", "--config", dest="root_config", type=Path, default=None, help="Path to .rulesync.yaml."
    )
    parser.add_argument(
        "--no-color", dest="root_no_color", action="store_true", default=False, help="Disable ANSI color."
    )

    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    p_init = sub.add_parser(
        "init",
        parents=[common],
        formatter_class=_CapUsageFormatter,
        help="Initialize .rulesync.yaml and source rules.",
    )
    p_init.add_argument(
        "--from",
        dest="from_file",
        type=Path,
        default=None,
        help="Import initial rules from an existing file.",
    )
    p_init.add_argument(
        "--source", default=DEFAULT_SOURCE_REL, help="Relative path for the source rules file."
    )
    p_init.add_argument(
        "-f", "--force", action="store_true", help="Overwrite existing .rulesync.yaml or source file."
    )

    p_sync = sub.add_parser(
        "sync",
        parents=[common],
        formatter_class=_CapUsageFormatter,
        help="Render and write target AI rule files.",
    )
    p_sync.add_argument(
        "-t", "--target", action="append", default=None, help="Target(s) to sync (repeatable)."
    )
    p_sync.add_argument("-n", "--dry-run", action="store_true", help="Preview changes without writing files.")
    sync_policy = p_sync.add_mutually_exclusive_group()
    sync_policy.add_argument(
        "-f", "--force", action="store_true", help="Adopt and overwrite existing unmanaged files."
    )
    sync_policy.add_argument(
        "--protect-edits",
        action="store_true",
        help="Abort the batch if a managed body, marker or adapter layout has changed locally.",
    )

    p_check = sub.add_parser(
        "check",
        parents=[common],
        formatter_class=_CapUsageFormatter,
        help="Verify target files match source rules.",
    )
    p_check.add_argument(
        "-t", "--target", action="append", default=None, help="Target(s) to check (repeatable)."
    )
    p_check.add_argument(
        "--diff", action="store_true", help="Show unified diff when content drift is detected."
    )

    p_clean = sub.add_parser(
        "clean",
        parents=[common],
        formatter_class=_CapUsageFormatter,
        help="Remove only rulesync-managed rule files.",
    )
    p_clean.add_argument(
        "-t", "--target", action="append", default=None, help="Target(s) to clean (repeatable)."
    )
    p_clean.add_argument(
        "-n", "--dry-run", action="store_true", help="Preview managed files that would be removed."
    )
    return parser


def _diff_ansi(dl: str) -> str:
    if dl.startswith("+") and not dl.startswith("+++"):
        return "32"
    if dl.startswith("-") and not dl.startswith("---"):
        return "31"
    return "36" if dl.startswith("@@") else "2"


def run_cli(
    argv: Sequence[str] | None = None, *, stdout: TextIO | None = None, stderr: TextIO | None = None
) -> int:
    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    args_list = sys.argv[1:] if argv is None else list(argv)
    if (
        ("--version" in args_list or "-V" in args_list)
        and "-h" not in args_list
        and "--help" not in args_list
    ):
        out.write(f"rulesync {__version__}\n")
        return int(ExitCode.OK)

    import contextlib
    from pathlib import Path

    parser = build_parser()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            ns = parser.parse_args(args_list)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else int(ExitCode.CONFIG_ERROR)

    if ns.command is None:
        parser.print_help(file=out)
        return int(ExitCode.OK)

    cfg_path: Path = ns.sub_config or ns.root_config or Path(DEFAULT_CONFIG_FILENAME)
    no_color = bool(ns.root_no_color or getattr(ns, "sub_no_color", False))
    color_out, color_err = _use_ansi(out, no_color), _use_ansi(err, no_color)

    from rulesync.engine import SyncStatus, run_check, run_clean, run_init, run_sync

    try:
        if ns.command == "init":
            rep_init = run_init(cfg_path, source_rel=ns.source, from_path=ns.from_file, force=ns.force)
            for kind, rel_path in rep_init.actions:
                out.write(f"  {_style(f'{kind:<12}', _STATUS_ANSI[kind], color_out)} {rel_path}\n")
            if rep_init.imported_from is not None:
                out.write(
                    f"\nImported source rules from {_style(rep_init.imported_from, '36', color_out)}.\n"
                    f"Next: review '.rulesync.yaml' and run {_style('rulesync sync --force', '1', color_out)} to adopt existing target files.\n"
                )
            else:
                out.write(
                    f"\nInitialized rulesync workspace. Next: edit your source rules and run {_style('rulesync sync', '1', color_out)}.\n"
                )
            return int(ExitCode.OK)

        if ns.command == "sync":
            rep_sync = run_sync(
                cfg_path,
                requested_targets=ns.target,
                dry_run=ns.dry_run,
                force=ns.force,
                protect_edits=ns.protect_edits,
            )
            if not rep_sync.items:
                out.write("No targets enabled. Enable targets in '.rulesync.yaml' or pass '--target'.\n")
                return int(ExitCode.OK)
            for item in rep_sync.items:
                _write_row(out, item.status.value, 16, item.target, item.rel_path, item.detail, color_out)
            if rep_sync.blocked:
                n_conf = sum(1 for i in rep_sync.items if i.status == SyncStatus.CONFLICT)
                out.write(
                    f"\n{_style('Sync aborted:', '1;31', color_out)} {n_conf} conflict(s) detected. No files were modified.\n"
                )
                return int(ExitCode.CONFLICT_OR_DRIFT)
            if rep_sync.dry_run:
                out.write(
                    f"\nDry run complete ({len(rep_sync.items)} target(s) inspected; no files written).\n"
                )
            else:
                written = sum(
                    1
                    for i in rep_sync.items
                    if i.status in (SyncStatus.CREATED, SyncStatus.UPDATED, SyncStatus.OVERWRITTEN)
                )
                out.write(
                    f"\nSync complete: {written} written, {len(rep_sync.items) - written} unchanged ({len(rep_sync.items)} total).\n"
                )
            return int(ExitCode.OK)

        if ns.command == "check":
            rep_chk = run_check(cfg_path, requested_targets=ns.target, include_diff=ns.diff)
            if not rep_chk.items:
                out.write("No targets enabled to check.\n")
                return int(ExitCode.OK)
            for c_item in rep_chk.items:
                _write_row(
                    out, c_item.status.value, 11, c_item.target, c_item.rel_path, c_item.detail, color_out
                )
                if c_item.diff:
                    for raw_line in c_item.diff.split("\n"):
                        dl = raw_line.rstrip("\r\n")
                        out.write(_style(f"      {dl}", _diff_ansi(dl), color_out) + "\n")
            if rep_chk.ok:
                out.write(f"\nAll {len(rep_chk.items)} target(s) are in sync.\n")
                return int(ExitCode.OK)
            out.write(
                f"\n{_style('Check failed:', '1;31', color_out)} {rep_chk.issue_count} issue(s) across {len(rep_chk.items)} target(s).\n"
            )
            return int(ExitCode.CONFLICT_OR_DRIFT)

        if ns.command == "clean":
            rep_cln = run_clean(cfg_path, requested_targets=ns.target, dry_run=ns.dry_run)
            for k_item in rep_cln.items:
                _write_row(
                    out, k_item.status.value, 14, k_item.target, k_item.rel_path, k_item.detail, color_out
                )
            if rep_cln.dry_run:
                n_rm = sum(1 for i in rep_cln.items if i.status.value == "WOULD REMOVE")
                out.write(f"\nDry run complete: {n_rm} managed file(s) would be removed.\n")
            else:
                removed = sum(1 for i in rep_cln.items if i.status.value == "REMOVED")
                skipped = sum(1 for i in rep_cln.items if i.status.value == "SKIPPED")
                out.write(f"\nClean complete: {removed} removed, {skipped} skipped.\n")
        return int(ExitCode.OK)
    except RulesyncError as exc:
        err.write(f"{_style('Error:', '1;31', color_err)} {exc}\n")
        return int(exc.exit_code)


def main() -> None:
    raise SystemExit(run_cli())


if __name__ == "__main__":
    main()
