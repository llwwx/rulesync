"""Test helper utilities for binary UTF-8/LF assertions and OS symlink probing."""

from __future__ import annotations

import os
from pathlib import Path


def assert_pure_utf8_lf(path: Path) -> str:
    """Assert a file on disk is valid UTF-8 without BOM, contains no CR bytes, and ends with LF."""
    assert path.exists(), f"Expected file to exist: {path}"
    assert not path.is_dir(), f"Expected regular file, got directory: {path}"
    raw = path.read_bytes()
    assert not raw.startswith(b"\xef\xbb\xbf"), f"Unexpected UTF-8 BOM in {path}"
    assert b"\r" not in raw, f"Unexpected CR (\\r) byte found in {path}"
    assert raw.endswith(b"\n"), f"Expected trailing LF (\\n) in {path}"
    return raw.decode("utf-8")


def try_create_symlink(
    link_path: Path, target_path: Path, *, target_is_directory: bool = False
) -> bool:
    """
    Attempt to create an OS symbolic link.
    Returns False only if the current OS user lacks symlink privileges (e.g. Windows WinError 1314).
    """
    try:
        os.symlink(target_path, link_path, target_is_directory=target_is_directory)
        return True
    except OSError:
        return False
