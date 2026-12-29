"""Subprocess execution for ephemeral tool invocations."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from .binaries import bin_directories
from .exceptions import CondaScriptError

# Run the activation scripts of the active environment, then a command.
ACTIVATE_SH = """\
for script in "$CONDA_PREFIX"/etc/conda/activate.d/*.sh; do . "$script"; done
"$@"
"""
ACTIVATE_BAT = """\
@ECHO OFF
FOR %%S IN ("%CONDA_PREFIX%\\etc\\conda\\activate.d\\*.bat") DO CALL "%%S"
%*
"""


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


def build_script_env(prefix: Path) -> dict[str, str]:
    """Like ``build_activated_env()``, but also run the ``activate.d`` scripts."""
    from conda.common.compat import on_win

    env = build_activated_env(prefix)
    activate_d = prefix / "etc" / "conda" / "activate.d"
    if not any(activate_d.glob("*.bat" if on_win else "*.sh")):
        return env

    code = "import json,os,sys;json.dump(dict(os.environ),open(sys.argv[1],'w'))"
    with tempfile.TemporaryDirectory() as directory:
        env_file = Path(directory) / "env.json"
        if on_win:
            wrapper = Path(directory) / "activate.bat"
            wrapper.write_text(ACTIVATE_BAT)
            command = [str(wrapper)]
        else:
            # Some of these scripts need bash, so prefer it like conda does.
            shell = shutil.which("bash") or "sh"
            command = [shell, "-c", ACTIVATE_SH, shell]
        # -I, so that a json.py in the current directory isn't imported.
        command += [sys.executable, "-I", "-c", code, str(env_file)]
        # The environment's scripts may print, which isn't the script's output.
        subprocess.run(command, env=env, stdout=subprocess.DEVNULL)  # noqa: S603
        if not env_file.is_file():
            raise CondaScriptError("the environment could not be activated")
        return json.loads(env_file.read_text())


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
