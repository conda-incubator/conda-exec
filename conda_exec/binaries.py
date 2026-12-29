"""Binary discovery in conda prefixes."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from conda.common.compat import on_win
from conda.common.path import BIN_DIRECTORY

WIN_EXTENSIONS = (".exe", ".bat", ".cmd")

if TYPE_CHECKING:
    from pathlib import Path


def bin_directories(prefix: Path) -> list[Path]:
    """Return the directories of a conda prefix that hold executables.

    That is ``bin/`` on Unix, and the directories that conda adds to ``PATH`` on
    Windows.
    """
    directories = [prefix / BIN_DIRECTORY]
    if on_win:
        directories += [
            prefix / "Library" / "bin",
            prefix,
            prefix / "bin",
            prefix / "Library" / "usr" / "bin",
            prefix / "Library" / "mingw-w64" / "bin",
        ]
    return directories


def find_binary(prefix: Path, name: str) -> Path | None:
    """Find a specific binary by name in a conda prefix.

    Checks the directories from ``bin_directories()`` in order. On Windows,
    tries ``.exe``, ``.bat``, and ``.cmd`` extensions.
    """
    try:
        resolved_prefix = prefix.resolve()
    except OSError:
        return None

    extensions = (*WIN_EXTENSIONS, "") if on_win else ("",)
    for bin_dir in bin_directories(prefix):
        for ext in extensions:
            candidate = bin_dir / f"{name}{ext}"
            if candidate.is_file() and is_within_prefix(candidate, resolved_prefix):
                return candidate

    return None


def find_program(name: str, path: str) -> str | None:
    """Find a program in the directories of a ``PATH`` value.

    On Windows, ``shutil.which()`` prefers the current directory, and doesn't
    add extensions to a name with a directory before Python 3.12.
    """
    directories = (
        [""] if os.path.dirname(name) else filter(None, path.split(os.pathsep))
    )
    extensions = (*WIN_EXTENSIONS, "") if on_win else ("",)
    for directory in directories:
        for ext in extensions:
            candidate = os.path.join(directory, f"{name}{ext}")
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                return candidate
    return None


def find_python(prefix: Path) -> Path | None:
    """Find the Python interpreter in a conda prefix.

    Uses conda's ``get_python_short_path()`` which knows that Python
    lives at the prefix root on Windows and in ``bin/`` on Unix.
    """
    from conda.common.path import get_python_short_path

    candidate = prefix / get_python_short_path()
    if candidate.is_file():
        return candidate
    return None


def is_within_prefix(path: Path, resolved_prefix: Path) -> bool:
    """Verify a binary resolves to a path within the prefix (symlink safety).

    The prefix should already be resolved by the caller to avoid
    repeated resolution when checking multiple candidates.
    """
    try:
        return path.resolve().is_relative_to(resolved_prefix)
    except (OSError, ValueError):
        return False
