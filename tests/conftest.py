"""Shared pytest fixtures."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture
def tmp_project(tmp_path: Path) -> Path:
    """Create and return an isolated temporary project directory."""
    proj = tmp_path / "workspace"
    proj.mkdir(parents=True, exist_ok=True)
    return proj
