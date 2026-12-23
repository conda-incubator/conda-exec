"""Subprocess execution for ephemeral tool invocations."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import TYPE_CHECKING

from .binaries import bin_directories

if TYPE_CHECKING:
    from pathlib import Path


def build_activated_env(prefix: Path) -> dict[str, str]:
    """Build a subprocess environment with conda activation applied."""
    from conda.activate import CmdExeActivator, PosixActivator
    from conda.common.compat import on_win

    # We only use build_activate() for its env var dicts, not shell scripts,
    # so the specific activator class only affects OS path conventions.
    activator_cls = CmdExeActivator if on_win else PosixActivator
    activator = activator_cls()
    activation = activator.build_activate(str(prefix))

    env = os.environ.copy()
    # conda returns some values, such as CONDA_SHLVL, as integers.
    env.update({k: str(v) for k, v in activation.get("export_vars", {}).items()})
    for var in activation.get("unset_vars", []):
        env.pop(var, None)
    return env


def run_command(command: list[str], env: dict[str, str] | None = None) -> int:
    """Run a command and return its exit code, leaving Ctrl+C to the command."""
    previous = signal.getsignal(signal.SIGINT)
    if previous != signal.SIG_IGN:
        # A handler, because the command would inherit SIG_IGN.
        signal.signal(signal.SIGINT, lambda signum, frame: None)
    try:
        returncode = subprocess.run(command, env=env).returncode  # noqa: S603
    finally:
        signal.signal(signal.SIGINT, previous)
    # Like a shell, report a command killed by signal N as 128 + N.
    return 128 - returncode if returncode < 0 else returncode


def run_in_prefix(
    prefix: Path,
    binary: Path,
    args: list[str],
    *,
    activate: bool = False,
) -> int:
    """Execute a binary from a conda prefix.

    When activate is False (default), prepends the prefix's bin directories
    to PATH. When activate is True, applies full conda activation
    (CONDA_PREFIX, custom env vars, etc.).

    Returns the tool's exit code.
    """
    if activate:
        env = build_activated_env(prefix)
    else:
        env = os.environ.copy()
        env["PATH"] = os.pathsep.join(
            [*map(str, bin_directories(prefix)), env.get("PATH", "")]
        )

    try:
        return run_command([str(binary), *args], env)
    except FileNotFoundError:
        print(f"conda exec: {binary.name}: command not found", file=sys.stderr)
        return 127
    except PermissionError:
        print(f"conda exec: {binary.name}: permission denied", file=sys.stderr)
        return 126
