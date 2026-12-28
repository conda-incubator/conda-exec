"""Tests for PEP 723 inline script metadata parsing and execution."""

from __future__ import annotations

import textwrap
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest
from conda.common.compat import on_win

from conda_exec.exceptions import ScriptMetadataError
from conda_exec.execute import execute_run
from conda_exec.lockfile import ScriptLockManager
from conda_exec.script import (
    ScriptMetadata,
    extract_script_block,
    extract_script_blocks,
    parse_script_metadata,
)

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from collections.abc import Callable


SCRIPT_CONDA_ONLY = textwrap.dedent("""\
    # /// script
    # [tool.conda]
    # dependencies = ["samtools>=1.19"]
    # channels = ["conda-forge", "bioconda"]
    # ///
    print("hello")
""")

SCRIPT_PYPI_ONLY = textwrap.dedent("""\
    # /// script
    # requires-python = ">=3.12"
    # dependencies = ["requests>=2.31", "rich"]
    # ///
    import requests
""")

SCRIPT_BOTH = textwrap.dedent("""\
    # /// script
    # requires-python = ">=3.12"
    # dependencies = ["requests"]
    #
    # [tool.conda]
    # channels = ["conda-forge", "bioconda"]
    # dependencies = ["samtools>=1.19"]
    # ///
    print("hello")
""")

SCRIPT_NO_METADATA = "print('hello world')\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # dependencies = ["requests"]
                # ///
            """),
            'dependencies = ["requests"]',
            id="simple",
        ),
        pytest.param(
            textwrap.dedent("""\
                #!/usr/bin/env python3
                # /// script
                # requires-python = ">=3.12"
                # dependencies = [
                #   "requests<3",
                #   "rich",
                # ]
                # ///
                import requests
            """),
            'requires-python = ">=3.12"\n'
            "dependencies = [\n"
            '  "requests<3",\n'
            '  "rich",\n'
            "]",
            id="multiline-with-shebang",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # dependencies = ["requests"]
                #
                # [tool.conda]
                # dependencies = ["samtools>=1.19"]
                # channels = ["conda-forge", "bioconda"]
                # ///
            """),
            'dependencies = ["requests"]\n'
            "\n"
            "[tool.conda]\n"
            'dependencies = ["samtools>=1.19"]\n'
            'channels = ["conda-forge", "bioconda"]',
            id="with-tool-conda",
        ),
        pytest.param(
            "print('hello')\n",
            None,
            id="no-block",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # dependencies = ["requests"]
            """),
            None,
            id="unclosed-block",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// notebook
                # dependencies = ["jupyter"]
                # ///
            """),
            None,
            id="wrong-block-type",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                not a comment line
                # ///
            """),
            None,
            id="invalid-line-inside-block",
        ),
    ],
)
def test_extract_script_block(text: str, expected: str | None):
    assert extract_script_block(text) == expected


def test_extract_script_block_unclosed_warns(capsys: pytest.CaptureFixture):
    text = textwrap.dedent("""\
        # /// script
        # dependencies = ["requests"]
    """)
    assert extract_script_block(text) is None
    assert "unclosed" in capsys.readouterr().err


def test_extract_script_block_from_file_iterator():
    lines = [
        "#!/usr/bin/env python3\n",
        "# /// script\n",
        '# dependencies = ["click"]\n',
        "# ///\n",
        "import click\n",
    ]
    assert extract_script_block(lines) == 'dependencies = ["click"]'


def test_extract_script_blocks_reads_metadata_and_lock_once():
    text = textwrap.dedent("""\
        # /// script
        # [tool.conda]
        # dependencies = ["click"]
        # ///
        # /// conda-exec-lock
        # # conda-exec-lock-input-sha256: abc
        # lock: true
        # ///
    """)

    blocks = extract_script_blocks(
        text,
        block_types=("script", "conda-exec-lock"),
        strict_block_types=("script",),
    )

    assert blocks["script"] == '[tool.conda]\ndependencies = ["click"]'
    assert blocks["conda-exec-lock"] == (
        "# conda-exec-lock-input-sha256: abc\nlock: true"
    )


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # [tool.conda]
                # dependencies = ["samtools>=1.19", "python=3.12"]
                # channels = ["conda-forge", "bioconda"]
                # ///
            """),
            ScriptMetadata(
                conda_dependencies=("samtools>=1.19", "python=3.12"),
                conda_channels=("conda-forge", "bioconda"),
            ),
            id="conda-only",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # requires-python = ">=3.11"
                # dependencies = ["requests>=2.31", "rich"]
                # ///
            """),
            ScriptMetadata(
                requires_python=">=3.11",
                pypi_dependencies=("requests>=2.31", "rich"),
            ),
            id="pypi-only",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # requires-python = ">=3.12"
                # dependencies = ["requests>=2.31", "rich"]
                #
                # [tool.conda]
                # channels = ["conda-forge", "bioconda"]
                # dependencies = ["samtools>=1.19"]
                # ///
            """),
            ScriptMetadata(
                requires_python=">=3.12",
                pypi_dependencies=("requests>=2.31", "rich"),
                conda_dependencies=("samtools>=1.19",),
                conda_channels=("conda-forge", "bioconda"),
            ),
            id="both",
        ),
        pytest.param(
            "print('hello')",
            None,
            id="no-block",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # ///
            """),
            ScriptMetadata(),
            id="empty-block",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # dependencies = []
                #
                # [tool.conda]
                # dependencies = []
                # channels = []
                # ///
            """),
            ScriptMetadata(),
            id="empty-deps",
        ),
    ],
)
def test_parse_script_metadata(text: str, expected: ScriptMetadata | None):
    assert parse_script_metadata(text) == expected


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # this is not valid toml [[[
                # ///
            """),
            "failed to parse TOML",
            id="malformed-toml",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # requires-python = 3.12
                # ///
            """),
            "'requires-python' must be a string",
            id="requires-python-type",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # dependencies = "requests"
                # ///
            """),
            "'dependencies' must be a list of strings",
            id="dependencies-scalar",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # dependencies = ["requests", 3]
                # ///
            """),
            "'dependencies' must be a list of strings",
            id="dependencies-non-string",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # tool = "conda"
                # ///
            """),
            "'tool' must be a table",
            id="tool-scalar",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # [tool]
                # conda = "nope"
                # ///
            """),
            "'tool.conda' must be a table",
            id="tool-conda-scalar",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # [tool.conda]
                # dependencies = "numpy"
                # ///
            """),
            "'tool.conda.dependencies' must be a list of strings",
            id="conda-dependencies-scalar",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # [tool.conda]
                # channels = ["conda-forge", 3]
                # ///
            """),
            "'tool.conda.channels' must be a list of strings",
            id="conda-channels-non-string",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                not a comment line
                # ///
            """),
            "metadata block lines must start",
            id="invalid-line",
        ),
        pytest.param(
            textwrap.dedent("""\
                # /// script
                # dependencies = ["requests"]
            """),
            "unclosed",
            id="unclosed-block",
        ),
    ],
)
def test_parse_script_metadata_rejects_invalid_metadata(
    text: str,
    expected: str,
):
    with pytest.raises(ScriptMetadataError, match=expected):
        parse_script_metadata(text)


def test_parse_script_metadata_from_file(tmp_path: Path):
    script = tmp_path / "test_script.py"
    script.write_text(
        textwrap.dedent("""\
        #!/usr/bin/env python3
        # /// script
        # dependencies = ["click"]
        # ///
        import click
    """)
    )
    result = parse_script_metadata(str(script))
    assert result is not None
    assert result.pypi_dependencies == ("click",)


def test_script_detection_routes_to_script_handler(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
):
    script = write_script(SCRIPT_NO_METADATA)
    calls: list[str] = []
    monkeypatch.setattr(
        "conda_exec.execute.execute_script",
        lambda args, path: (calls.append("script"), 0)[1],
    )
    args = parser.parse_args([str(script)])
    execute_run(args)
    assert calls == ["script"]


def test_script_no_metadata_runs_directly(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
):
    script = write_script(SCRIPT_NO_METADATA)
    run_calls: list[list[str]] = []

    def record_run(binary_args, **kwargs):
        import subprocess

        run_calls.append(binary_args)
        return subprocess.CompletedProcess(binary_args, 0)

    monkeypatch.setattr("subprocess.run", record_run)
    args = parser.parse_args([str(script)])
    rc = execute_run(args)
    assert rc == 0
    assert len(run_calls) == 1
    assert str(script.resolve()) in run_calls[0][1]


@pytest.mark.skipif(on_win, reason="os.kill cannot send Ctrl+C on Windows")
def test_script_no_metadata_killed_by_ctrl_c(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
):
    script = write_script("import os, signal; os.kill(os.getpid(), signal.SIGINT)")
    assert execute_run(parser.parse_args([str(script)])) == 130


def test_script_lock_without_metadata_fails(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    capsys: pytest.CaptureFixture,
):
    script = write_script(SCRIPT_NO_METADATA)

    args = parser.parse_args(["--lock", str(script)])
    rc = execute_run(args)
    err = capsys.readouterr().err

    assert rc == 1
    assert "cannot generate lock data" in err


@pytest.mark.parametrize(
    ("content", "pypi_available", "expected_specs", "expected_channels"),
    [
        pytest.param(
            SCRIPT_CONDA_ONLY,
            False,
            ["samtools>=1.19"],
            ["bioconda"],
            id="conda-only",
        ),
        pytest.param(
            SCRIPT_PYPI_ONLY,
            True,
            ["requests>=2.31", "rich"],
            ["conda-pypi"],
            id="pypi-only",
        ),
        pytest.param(
            SCRIPT_BOTH,
            True,
            ["samtools>=1.19", "requests"],
            ["bioconda", "conda-pypi"],
            id="both",
        ),
    ],
)
def test_script_env_specs_and_channels(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
    content: str,
    pypi_available: bool,
    expected_specs: list[str],
    expected_channels: list[str],
):
    script = write_script(content)
    if pypi_available:
        monkeypatch.setattr("conda_exec.pypi.is_available", lambda: True)

    args = parser.parse_args([str(script)])
    rc = execute_run(args)
    assert rc == 0
    assert len(script_env) == 1
    for spec in expected_specs:
        assert spec in script_env[0]["specs"]
    for channel in expected_channels:
        assert channel in script_env[0]["channels"]
    assert any(s.startswith("python") for s in script_env[0]["specs"])


def test_script_uses_configured_channels_when_metadata_has_none(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
):
    configured = ["https://repo.anaconda.com/pkgs/main"]
    monkeypatch.setattr(
        "conda_exec.execute.context",
        SimpleNamespace(channels=configured, use_local=False),
    )
    script = write_script(SCRIPT_NO_METADATA)

    rc = execute_run(parser.parse_args(["--with", "pytest", str(script)]))

    assert rc == 0
    assert script_env[0]["channels"] == configured


def test_script_metadata_channels_skip_configured_channels(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "conda_exec.execute.context",
        SimpleNamespace(use_local=False),
    )
    script = write_script(SCRIPT_CONDA_ONLY)

    rc = execute_run(parser.parse_args([str(script)]))

    assert rc == 0
    assert script_env[0]["channels"] == ["conda-forge", "bioconda"]


def test_script_pypi_deps_without_conda_pypi_fails(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
):
    script = write_script(SCRIPT_PYPI_ONLY)
    monkeypatch.setattr("conda_exec.pypi.is_available", lambda: False)

    args = parser.parse_args([str(script)])
    rc = execute_run(args)
    assert rc == 1
    err = capsys.readouterr().err
    assert "conda-pypi is not installed" in err


def test_script_invalid_metadata_fails_without_running_directly(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
):
    script = write_script(
        "# /// script\n# dependencies = \"requests\"\n# ///\nprint('should not run')\n"
    )
    run_calls: list[list[str]] = []
    monkeypatch.setattr(
        "subprocess.run",
        lambda binary_args, **kwargs: run_calls.append(binary_args),
    )

    args = parser.parse_args([str(script)])
    rc = execute_run(args)
    err = capsys.readouterr().err
    assert rc == 1
    assert "invalid inline script metadata" in err
    assert "dependencies" in err
    assert run_calls == []


def test_script_with_cli_extras(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "conda_exec.execute.context",
        SimpleNamespace(use_local=False),
    )
    script = write_script(SCRIPT_CONDA_ONLY)
    args = parser.parse_args(["--with", "pytest", "-c", "defaults", str(script)])
    rc = execute_run(args)
    assert rc == 0
    assert len(script_env) == 1
    assert "pytest" in script_env[0]["specs"]
    assert "defaults" in script_env[0]["channels"]


def test_script_lock_writes_sidecar(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
):
    script = write_script(SCRIPT_CONDA_ONLY)
    monkeypatch.setattr(
        "conda_exec.lockfile.ScriptLockManager.export_content",
        lambda self, prefix, platforms=None: "lock: true\n",
    )

    args = parser.parse_args(["--lock", str(script)])
    rc = execute_run(args)

    lock_path = ScriptLockManager().default_sidecar_path(script)
    lock_content = lock_path.read_text()
    assert rc == 0
    assert len(script_env) == 1
    assert "# conda-exec-lock-input-sha256:" in lock_content
    assert lock_content.endswith("lock: true\n")
    assert f"Wrote lock data to {lock_path}" in capsys.readouterr().err


def test_script_lock_embeds_lock_data(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
):
    script = write_script(SCRIPT_CONDA_ONLY)
    monkeypatch.setattr(
        "conda_exec.lockfile.ScriptLockManager.export_content",
        lambda self, prefix, platforms=None: "lock: true\n",
    )

    args = parser.parse_args(["--lock", "--embed", str(script)])
    rc = execute_run(args)

    content = script.read_text()
    assert rc == 0
    assert len(script_env) == 1
    assert "# /// conda-exec-lock\n" in content
    assert "# # conda-exec-lock-input-sha256:" in content
    assert "# lock: true\n" in content
    assert f"Wrote lock data to {script}" in capsys.readouterr().err


def test_script_lock_passes_platforms_to_export(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
):
    script = write_script(SCRIPT_CONDA_ONLY)
    received_platforms: list[list[str] | None] = []

    def export_lock_content(
        self,
        prefix: Path,
        platforms: list[str] | None = None,
    ) -> str:
        received_platforms.append(platforms)
        return "lock: true\n"

    monkeypatch.setattr(
        "conda_exec.lockfile.ScriptLockManager.export_content",
        export_lock_content,
    )

    args = parser.parse_args(
        ["--lock", "--platform", "linux-64", "--platform", "osx-arm64", str(script)]
    )
    rc = execute_run(args)

    assert rc == 0
    assert len(script_env) == 1
    assert received_platforms == [["linux-64", "osx-arm64"]]


def test_script_uses_embedded_lock_before_solving(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
):
    manager = ScriptLockManager()
    script = write_script("print('hello')\n")
    manager.write_embedded(
        script,
        manager.add_input_digest("embedded: true\n", manager.input_digest(None)),
    )
    received: list[str] = []

    def get_or_create_from_lock(self, key, content):
        received.append(content)
        return Path("/fake"), False

    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create_from_lock",
        get_or_create_from_lock,
    )
    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.create",
        lambda self, key, specs, channels: pytest.fail("solver should not run"),
    )
    monkeypatch.setattr(
        "conda_exec.binaries.find_python",
        lambda prefix: Path("/fake/bin/python"),
    )
    monkeypatch.setattr("conda_exec.run.run_in_prefix", lambda *args, **kwargs: 0)

    args = parser.parse_args([str(script)])
    rc = execute_run(args)

    assert rc == 0
    assert len(received) == 1
    assert received[0].endswith("embedded: true")


def test_script_ignores_mismatched_lock_digest(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
):
    script = write_script(SCRIPT_CONDA_ONLY)
    manager = ScriptLockManager()
    manager.write_sidecar(
        script,
        manager.add_input_digest("stale: true\n", "different"),
    )

    args = parser.parse_args([str(script)])
    rc = execute_run(args)

    assert rc == 0
    assert len(script_env) == 1


def test_script_ignore_lock_solves_from_metadata(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
):
    script = write_script(SCRIPT_CONDA_ONLY)
    manager = ScriptLockManager()
    metadata = parse_script_metadata(SCRIPT_CONDA_ONLY)
    manager.write_sidecar(
        script,
        manager.add_input_digest(
            "lock: true\n",
            manager.input_digest(metadata),
        ),
    )

    args = parser.parse_args(["--ignore-lock", str(script)])
    rc = execute_run(args)

    assert rc == 0
    assert len(script_env) == 1


def test_script_falls_back_when_lock_is_unusable(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
):
    script = write_script(
        "# /// script\n"
        "# [tool.conda]\n"
        '# dependencies = ["samtools>=1.19"]\n'
        "# ///\n"
        "print('hello')\n"
    )
    manager = ScriptLockManager()
    metadata = parse_script_metadata(script.read_text())
    manager.write_embedded(
        script,
        manager.add_input_digest("stale: true\n", manager.input_digest(metadata)),
    )

    def fail_from_lock(self, key, content):
        from conda_exec.exceptions import ScriptLockError

        raise ScriptLockError("platform is missing")

    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create_from_lock",
        fail_from_lock,
    )

    args = parser.parse_args([str(script)])
    rc = execute_run(args)

    assert rc == 0
    assert len(script_env) == 1
    assert "ignoring unusable embedded lock data" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("extra_argv", "expected_in_args", "not_expected"),
    [
        pytest.param(
            ["--verbose", "output.txt"],
            ["--verbose", "output.txt"],
            [],
            id="passthrough",
        ),
        pytest.param(
            ["--", "--flag"],
            ["--flag"],
            ["--"],
            id="separator-stripped",
        ),
    ],
)
def test_script_tool_args(
    exec_home: Path,
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    solver_calls: list[dict],
    monkeypatch: pytest.MonkeyPatch,
    extra_argv: list[str],
    expected_in_args: list[str],
    not_expected: list[str],
):
    from conda.common.compat import on_win

    script = write_script(SCRIPT_CONDA_ONLY)
    received: list[tuple] = []

    def fake_find_python(prefix: Path) -> Path | None:
        import stat

        python_name = "python.exe" if on_win else "python"
        python_short = python_name if on_win else f"bin/{python_name}"
        python = prefix / python_short
        python.parent.mkdir(parents=True, exist_ok=True)
        if on_win:
            python.write_text("")
        else:
            python.write_text("#!/bin/sh\n")
            python.chmod(python.stat().st_mode | stat.S_IXUSR)
        return python

    monkeypatch.setattr("conda_exec.binaries.find_python", fake_find_python)
    monkeypatch.setattr(
        "conda_exec.run.run_in_prefix",
        lambda prefix, binary, args, **kw: (
            received.append((prefix, binary, args)),
            0,
        )[1],
    )

    args = parser.parse_args([str(script), *extra_argv])
    rc = execute_run(args)
    assert rc == 0
    assert len(received) == 1
    run_args = received[0][2]
    assert str(script.resolve()) == run_args[0]
    for val in expected_in_args:
        assert val in run_args
    for val in not_expected:
        assert val not in run_args


def test_script_python_not_found_in_env(
    exec_home: Path,
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    solver_calls: list[dict],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
):
    script = write_script(SCRIPT_CONDA_ONLY)
    monkeypatch.setattr("conda_exec.binaries.find_python", lambda prefix: None)

    args = parser.parse_args([str(script)])
    rc = execute_run(args)
    assert rc == 1
    assert "python not found" in capsys.readouterr().err


def test_script_requires_python_becomes_spec(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
):
    script = write_script(SCRIPT_PYPI_ONLY)
    monkeypatch.setattr("conda_exec.pypi.is_available", lambda: True)

    args = parser.parse_args([str(script)])
    execute_run(args)
    assert "python >=3.12" in script_env[0]["specs"]


@pytest.mark.parametrize("dependency", ["python-dateutil", "python", "python=3.12"])
def test_script_requires_python_with_python_dependency(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    dependency: str,
):
    script = write_script(
        "# /// script\n"
        '# requires-python = "<3.13"\n'
        "# [tool.conda]\n"
        f'# dependencies = ["{dependency}"]\n'
        "# ///\n"
    )

    execute_run(parser.parse_args([str(script)]))
    assert script_env[0]["specs"] == [dependency, "python <3.13"]


def test_script_requires_python_only_creates_env(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
):
    script = write_script(
        "# /// script\n# requires-python = \">=3.12\"\n# ///\nprint('hello')\n"
    )

    args = parser.parse_args([str(script)])
    rc = execute_run(args)
    assert rc == 0
    assert len(script_env) == 1
    assert script_env[0]["specs"] == ["python >=3.12"]


@pytest.mark.usefixtures("script_env")
def test_script_refresh_removes_cache(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
):
    script = write_script(SCRIPT_CONDA_ONLY)
    removed: list[str] = []
    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.remove_all",
        lambda self, key: removed.append(key),
    )

    args = parser.parse_args(["--refresh", str(script)])
    rc = execute_run(args)
    assert rc == 0
    assert len(removed) == 1


def test_script_cache_key_deterministic(
    exec_home: Path,
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
):
    script = write_script(SCRIPT_CONDA_ONLY)

    args = parser.parse_args([str(script)])
    execute_run(args)
    key1 = script_env[0]["key"]

    import shutil

    envs = exec_home / "envs"
    for child in envs.iterdir():
        shutil.rmtree(child)
    script_env.clear()

    execute_run(args)
    key2 = script_env[0]["key"]

    assert key1 == key2
    assert key1.startswith("script--")


@pytest.mark.parametrize(
    ("first_argv", "second_argv"),
    [
        pytest.param(
            ["--with", "numpy"],
            ["--with", "pandas"],
            id="with-specs",
        ),
        pytest.param(
            ["-c", "conda-forge"],
            ["-c", "defaults"],
            id="channels",
        ),
    ],
)
def test_script_cache_key_includes_cli_extras(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    first_argv: list[str],
    second_argv: list[str],
):
    script = write_script(SCRIPT_CONDA_ONLY)

    first_args = parser.parse_args([*first_argv, str(script)])
    second_args = parser.parse_args([*second_argv, str(script)])

    assert execute_run(first_args) == 0
    assert execute_run(second_args) == 0

    first_key = script_env[0]["key"]
    second_key = script_env[1]["key"]
    assert first_key != second_key
    assert first_key.startswith("script--")
    assert second_key.startswith("script--")


def test_parse_script_metadata_skips_large_file(tmp_path: Path):
    from conda_exec.script import MAX_SCRIPT_SIZE

    script = tmp_path / "large.py"
    script.write_text("# /// script\n# dependencies = ['x']\n# ///\n")
    import os

    os.truncate(script, MAX_SCRIPT_SIZE + 1)
    assert parse_script_metadata(str(script)) is None


@pytest.mark.usefixtures("exec_home", "solver_calls")
def test_script_requires_python_mismatch(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
):
    """When the resolved Python violates requires-python, give a clear error."""
    import stat

    from conda.common.compat import on_win

    script = write_script(
        "# /// script\n"
        '# requires-python = ">=3.99"\n'
        "# [tool.conda]\n"
        '# dependencies = ["numpy"]\n'
        "# ///\n"
        "print('hello')\n"
    )

    python_name = "python.exe" if on_win else "python"
    python_short = python_name if on_win else f"bin/{python_name}"

    def fake_find_python(prefix: Path) -> Path | None:
        python = prefix / python_short
        python.parent.mkdir(parents=True, exist_ok=True)
        if on_win:
            python.write_text("")
        else:
            python.write_text("#!/bin/sh\n")
            python.chmod(python.stat().st_mode | stat.S_IXUSR)
        return python

    class FakeRecord:
        version = "3.12.4"

    class FakePrefixData:
        def __init__(self, *_args):
            pass

        def get(self, name, default=None):
            if name == "python":
                return FakeRecord()
            return default

    monkeypatch.setattr("conda_exec.binaries.find_python", fake_find_python)
    monkeypatch.setattr(
        "conda.core.prefix_data.PrefixData",
        FakePrefixData,
    )

    args = parser.parse_args([str(script)])
    rc = execute_run(args)
    assert rc == 1
    err = capsys.readouterr().err
    assert "requires Python >=3.99" in err
    assert "3.12.4" in err


def test_script_no_metadata_with_cli_extras(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    script_env: list[dict],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "conda_exec.execute.context",
        SimpleNamespace(channels=["defaults"], use_local=False),
    )
    script = write_script(SCRIPT_NO_METADATA)
    args = parser.parse_args(["--with", "numpy", "-c", "defaults", str(script)])
    rc = execute_run(args)
    assert rc == 0
    assert len(script_env) == 1
    assert "numpy" in script_env[0]["specs"]
    assert "defaults" in script_env[0]["channels"]
