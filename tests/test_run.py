"""Tests for conda_exec.run."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from conda.common.compat import on_win

if TYPE_CHECKING:
    from pytest_subprocess import FakeProcess

from conda_exec.exceptions import CondaScriptError
from conda_exec.run import build_activated_env, build_script_env, run_in_prefix


@pytest.fixture
def patch_bin_dir(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("conda_exec.binaries.BIN_DIRECTORY", "bin")
    monkeypatch.setattr("conda_exec.binaries.on_win", False)


@pytest.mark.usefixtures("patch_bin_dir")
def test_run_in_prefix_prepends_path(
    prefix: Path,
    binary: Path,
    fp: FakeProcess,
):
    recorder = fp.register([str(binary), "--check", "."], returncode=0)

    rc = run_in_prefix(prefix, binary, ["--check", "."])
    assert rc == 0
    assert recorder.call_count() == 1

    env = recorder.first_call.kwargs["env"]
    assert str(prefix / "bin") in env["PATH"].split(os.pathsep)


def test_run_in_prefix_prepends_windows_paths(
    prefix: Path,
    binary: Path,
    fp: FakeProcess,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr("conda_exec.binaries.BIN_DIRECTORY", "Scripts")
    monkeypatch.setattr("conda_exec.binaries.on_win", True)
    recorder = fp.register([str(binary)], returncode=0)

    run_in_prefix(prefix, binary, [])

    path = recorder.first_call.kwargs["env"]["PATH"].split(os.pathsep)
    assert path[:6] == [
        str(prefix / "Scripts"),
        str(prefix / "Library" / "bin"),
        str(prefix),
        str(prefix / "bin"),
        str(prefix / "Library" / "usr" / "bin"),
        str(prefix / "Library" / "mingw-w64" / "bin"),
    ]


@pytest.mark.usefixtures("patch_bin_dir")
def test_run_in_prefix_forwards_exit_code(
    prefix: Path,
    binary: Path,
    fp: FakeProcess,
):
    fp.register([str(binary)], returncode=42)
    rc = run_in_prefix(prefix, binary, [])
    assert rc == 42


@pytest.mark.skipif(on_win, reason="os.kill cannot send Ctrl+C on Windows")
@pytest.mark.parametrize(
    ("code", "exit_code"),
    [
        pytest.param(
            "os.kill(os.getppid(), signal.SIGINT); time.sleep(0.5); sys.exit(7)",
            7,
            id="handled-by-tool",
        ),
        pytest.param("os.kill(os.getpid(), signal.SIGINT)", 130, id="kills-tool"),
    ],
)
def test_run_in_prefix_leaves_ctrl_c_to_tool(prefix: Path, code: str, exit_code: int):
    code = f"import os, signal, sys, time; {code}"
    assert run_in_prefix(prefix, Path(sys.executable), ["-c", code]) == exit_code
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


@pytest.mark.skipif(on_win, reason="Windows tools do not inherit signal settings")
def test_run_in_prefix_keeps_ctrl_c_ignored(prefix: Path):
    code = "import signal; exit(signal.getsignal(signal.SIGINT) != signal.SIG_IGN)"
    previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        assert run_in_prefix(prefix, Path(sys.executable), ["-c", code]) == 0
    finally:
        signal.signal(signal.SIGINT, previous)


def raise_on_run(exc: Exception):
    """Return a callable that raises the given exception."""

    def raiser(*args, **kwargs):
        raise exc

    return raiser


@pytest.mark.usefixtures("patch_bin_dir")
@pytest.mark.parametrize(
    ("exception", "exit_code", "expected_message"),
    [
        pytest.param(
            FileNotFoundError("mytool"),
            127,
            "command not found",
            id="file-not-found",
        ),
        pytest.param(
            PermissionError("mytool"),
            126,
            "permission denied",
            id="permission-denied",
        ),
    ],
)
def test_run_in_prefix_subprocess_error(
    prefix: Path,
    binary: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    exception: Exception,
    exit_code: int,
    expected_message: str,
):
    monkeypatch.setattr(subprocess, "run", raise_on_run(exception))
    rc = run_in_prefix(prefix, binary, [])
    assert rc == exit_code
    assert expected_message in capsys.readouterr().err


@pytest.mark.usefixtures("patch_bin_dir")
def test_run_in_prefix_with_activate(
    prefix: Path,
    binary: Path,
    fp: FakeProcess,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "conda_exec.run.build_activated_env",
        lambda env_prefix: {
            "PATH": str(prefix / "bin"),
            "CONDA_PREFIX": str(prefix),
        },
    )
    recorder = fp.register([str(binary)], returncode=0)

    rc = run_in_prefix(prefix, binary, [], activate=True)
    assert rc == 0
    env = recorder.first_call.kwargs["env"]
    assert env["CONDA_PREFIX"] == str(prefix)


def test_build_activated_env(
    prefix: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    fake_activation = {
        "export_vars": {"CONDA_PREFIX": str(prefix), "MY_VAR": "hello"},
        "unset_vars": ["CONDA_OLD_VAR"],
    }

    class FakeActivator:
        def build_activate(self, prefix_str):
            return fake_activation

    monkeypatch.setattr("conda.common.compat.on_win", False)
    monkeypatch.setattr("conda.activate.PosixActivator", FakeActivator)
    monkeypatch.setenv("CONDA_OLD_VAR", "should-be-removed")

    env = build_activated_env(prefix)
    assert env["CONDA_PREFIX"] == str(prefix)
    assert env["MY_VAR"] == "hello"
    assert "CONDA_OLD_VAR" not in env


def test_build_activated_env_with_conda_activator(
    prefix: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.delenv("CONDA_SHLVL", raising=False)

    env = build_activated_env(prefix)
    assert env["CONDA_PREFIX"] == str(prefix)
    assert env["CONDA_SHLVL"] == "1"
    assert all(isinstance(value, str) for value in env.values())


@pytest.fixture
def activate_script(prefix: Path) -> Path:
    """An activation script of a package in the environment."""
    (prefix / "conda-meta").mkdir(exist_ok=True)
    (prefix / "conda-meta" / "history").touch()
    directory = prefix / "etc" / "conda" / "activate.d"
    directory.mkdir(parents=True)
    return directory / ("compiler.bat" if on_win else "compiler.sh")


def test_build_script_env_runs_activation_scripts(
    prefix: Path,
    activate_script: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capfd: pytest.CaptureFixture,
):
    # Files next to the user's script must not replace Python's modules.
    (tmp_path / "json.py").write_text("raise SystemExit(1)")
    monkeypatch.chdir(tmp_path)
    set_variable = "set CC=my cc" if on_win else "export CC='my cc'"
    activate_script.write_text(f"echo activating\n{set_variable}\n")

    env = build_script_env(prefix)

    assert env["CC"] == "my cc"
    assert os.path.samefile(env["CONDA_PREFIX"], prefix)
    assert capfd.readouterr().out == ""


def test_build_script_env_reports_failed_activation(
    prefix: Path, activate_script: Path
):
    activate_script.write_text("exit 1\n")
    with pytest.raises(CondaScriptError):
        build_script_env(prefix)
