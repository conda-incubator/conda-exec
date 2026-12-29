"""Tests for conda_exec.cli -- parser configuration and dispatch."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from conda_exec.cli import (
    COMPLETION_ALIAS_CE,
    COMPLETION_SOURCE_CACHED_TOOL,
    COMPLETION_TYPE_CHANNEL,
    COMPLETION_TYPE_FILE,
    COMPLETION_TYPE_PACKAGE_SPEC,
    CONDA_EXEC_HOME_ENV_VAR,
    execute,
)
from conda_exec.execute import execute_run

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from collections.abc import Callable
    from pathlib import Path


def test_parse_bare_tool(parser: ArgumentParser):
    args = parser.parse_args(["ruff"])
    assert args.tool == "ruff"
    assert args.tool_args == []
    assert args.channel is None
    assert args.with_specs is None


@pytest.mark.parametrize(
    ("argv", "attr", "expected"),
    [
        (["ruff", "check", "."], "tool_args", ["check", "."]),
        (["ruff", "--", "--check", "."], "tool_args", ["--check", "."]),
        (["-c", "bioconda", "samtools"], "channel", ["bioconda"]),
        (["ruff>=0.4"], "tool", "ruff>=0.4"),
        (["--activate", "ruff"], "activate", True),
        (["ruff"], "activate", False),
        (["--refresh", "ruff"], "refresh", True),
        (["ruff"], "refresh", False),
        (["--ignore-lock", "ruff"], "ignore_lock", True),
        (["--list"], "list_mode", True),
        (["--list", "--json"], "json_output", True),
        (["--clean"], "clean_mode", True),
        (["--clean", "--all"], "remove_all", True),
        (["--clean", "--older-than", "7"], "older_than", 7),
        (["--clean", "--dry-run"], "dry_run", True),
        (["--clean", "-y"], "yes", True),
        (["--clean", "ruff"], "tool", "ruff"),
    ],
    ids=[
        "tool-with-args",
        "tool-with-separator",
        "channel",
        "matchspec",
        "activate",
        "no-activate-default",
        "refresh",
        "no-refresh-default",
        "ignore-lock",
        "list",
        "list-json",
        "clean",
        "clean-all",
        "clean-older-than",
        "clean-dry-run",
        "clean-yes",
        "clean-tool-filter",
    ],
)
def test_parse_flag(
    parser: ArgumentParser,
    argv: list[str],
    attr: str,
    expected: object,
):
    args = parser.parse_args(argv)
    assert getattr(args, attr) == expected


def test_parse_multiple_channels(parser: ArgumentParser):
    args = parser.parse_args(["-c", "bioconda", "-c", "defaults", "samtools"])
    assert args.channel == ["bioconda", "defaults"]


def test_parser_help_describes_configured_channels(parser: ArgumentParser):
    help_text = " ".join(parser.format_help().split())
    assert "defaults or channels from .condarc are searched" in help_text
    assert "--override-channels" in help_text


def test_parser_help_describes_clean_age_and_all(parser: ArgumentParser):
    help_text = " ".join(parser.format_help().split())
    assert "older than --older-than days" in help_text
    assert "use --all to remove every cached environment" in help_text
    assert "Remove all cached environments, regardless of age" in help_text


def test_parse_with_specs(parser: ArgumentParser):
    args = parser.parse_args(["--with", "pytest", "--with", "python=3.12", "ruff"])
    assert args.with_specs == ["pytest", "python=3.12"]
    assert args.tool == "ruff"


def test_parser_exposes_completion_metadata(parser: ArgumentParser):
    actions = {action.dest: action for action in parser._actions}

    assert parser.completion_aliases == {COMPLETION_ALIAS_CE: ["exec"]}
    assert actions["channel"].completion_type == COMPLETION_TYPE_CHANNEL
    assert actions["with_specs"].completion_type == COMPLETION_TYPE_PACKAGE_SPEC
    assert not hasattr(actions["tool"], "completion_type")
    assert actions["tool"].completion == {
        "sources": [COMPLETION_SOURCE_CACHED_TOOL, COMPLETION_TYPE_PACKAGE_SPEC],
        "rules": [
            {
                "when_options": ["--clean"],
                "sources": [COMPLETION_SOURCE_CACHED_TOOL],
            },
            {
                "when_options": ["--lock"],
                "sources": [COMPLETION_TYPE_FILE],
            },
        ],
    }


def test_parser_exposes_cached_tool_runtime_source(parser: ArgumentParser):
    assert parser.completion_runtime_sources == {
        COMPLETION_SOURCE_CACHED_TOOL: {
            "kind": "directory_entries",
            "description": "cached tool",
            "group": "tool",
            "env_var": CONDA_EXEC_HOME_ENV_VAR,
            "env_suffix": ["envs"],
            "home_suffix": [".conda", "exec", "envs"],
            "entry_type": "directory",
            "strip_suffix": "--",
            "max_entries": 10_000,
        },
    }


def test_parse_lock_script(
    parser: ArgumentParser,
    write_script,
):
    script = write_script("print('hello')\n")

    args = parser.parse_args(["--lock", str(script)])

    assert args.lock is True
    assert args.tool == str(script)


def test_parse_lock_embed_script(
    parser: ArgumentParser,
    write_script,
):
    script = write_script("print('hello')\n")

    args = parser.parse_args(["--lock", "--embed", str(script)])

    assert args.lock is True
    assert args.embed is True
    assert args.tool == str(script)


def test_parse_lock_platforms(
    parser: ArgumentParser,
    write_script,
):
    script = write_script("print('hello')\n")

    args = parser.parse_args(
        ["--lock", "--platform", "linux-64", "--platform", "osx-arm64", str(script)]
    )

    assert args.lock_platforms == ["linux-64", "osx-arm64"]


def test_parse_all_options(parser: ArgumentParser):
    args = parser.parse_args(
        [
            "-c",
            "bioconda",
            "--with",
            "pytest",
            "--activate",
            "--refresh",
            "ruff>=0.4",
            "check",
            ".",
        ]
    )
    assert args.channel == ["bioconda"]
    assert args.with_specs == ["pytest"]
    assert args.activate is True
    assert args.refresh is True
    assert args.tool == "ruff>=0.4"
    assert args.tool_args == ["check", "."]


def test_list_clean_mutually_exclusive(parser: ArgumentParser):
    with pytest.raises(SystemExit):
        parser.parse_args(["--list", "--clean"])


@pytest.mark.parametrize(
    ("argv", "target", "label"),
    [
        (["--list"], "conda_exec.list.execute_list", "list"),
        (["--clean"], "conda_exec.clean.execute_clean", "clean"),
        (["ruff"], "conda_exec.execute.execute_run", "run"),
    ],
    ids=["list", "clean", "run"],
)
def test_dispatch(
    parser: ArgumentParser,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    target: str,
    label: str,
):
    calls: list[str] = []
    monkeypatch.setattr(target, lambda args: (calls.append(label), 0)[1])
    monkeypatch.setattr("conda_exec.auto_clean.auto_clean_after_success", lambda: None)
    args = parser.parse_args(argv)
    rc = execute(args)
    assert rc == 0
    assert calls == [label]


def test_dispatch_run_auto_cleans_after_success(
    parser: ArgumentParser,
    monkeypatch: pytest.MonkeyPatch,
):
    calls: list[str] = []
    monkeypatch.setattr(
        "conda_exec.execute.execute_run",
        lambda args: (calls.append("run"), 0)[1],
    )
    monkeypatch.setattr(
        "conda_exec.auto_clean.auto_clean_after_success",
        lambda: calls.append("auto-clean"),
    )

    args = parser.parse_args(["ruff"])
    rc = execute(args)

    assert rc == 0
    assert calls == ["run", "auto-clean"]


def test_dispatch_run_skips_auto_clean_after_failure(
    parser: ArgumentParser,
    monkeypatch: pytest.MonkeyPatch,
):
    calls: list[str] = []
    monkeypatch.setattr(
        "conda_exec.execute.execute_run",
        lambda args: (calls.append("run"), 1)[1],
    )
    monkeypatch.setattr(
        "conda_exec.auto_clean.auto_clean_after_success",
        lambda: calls.append("auto-clean"),
    )

    args = parser.parse_args(["ruff"])
    rc = execute(args)

    assert rc == 1
    assert calls == ["run"]


def test_dispatch_list_passes_json(
    parser: ArgumentParser, monkeypatch: pytest.MonkeyPatch
):
    received_args: list = []
    monkeypatch.setattr(
        "conda_exec.list.execute_list",
        lambda args: (received_args.append(args), 0)[1],
    )
    args = parser.parse_args(["--list", "--json"])
    execute(args)
    assert received_args[0].json_output is True


def test_dispatch_clean_passes_flags(
    parser: ArgumentParser, monkeypatch: pytest.MonkeyPatch
):
    received_args: list = []
    monkeypatch.setattr(
        "conda_exec.clean.execute_clean",
        lambda args: (received_args.append(args), 0)[1],
    )
    args = parser.parse_args(["--clean", "--all", "--dry-run", "ruff"])
    execute(args)
    assert received_args[0].remove_all is True
    assert received_args[0].dry_run is True
    assert received_args[0].tool == "ruff"


def test_parse_embed_requires_lock(
    parser: ArgumentParser,
    capsys: pytest.CaptureFixture,
    write_script,
):
    script = write_script("print('hello')\n")

    with pytest.raises(SystemExit):
        parser.parse_args(["--embed", str(script)])
    assert "--embed requires --lock" in capsys.readouterr().err


def test_execute_run_missing_tool(
    parser: ArgumentParser,
    capsys: pytest.CaptureFixture,
):
    args = parser.parse_args([])
    rc = execute_run(args)
    assert rc == 2
    assert "missing TOOL argument" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--script", "missing"], "script file not found"),
        (["--script", "--spec", "jq", "hello"], "--spec doesn't work with script"),
        (["--spec", "jq", "https://example.com/a.py"], "--spec doesn't work with"),
        (["--lock", "https://example.com/a.py"], "--lock is only supported"),
    ],
    ids=["missing", "spec", "url-spec", "url-lock"],
)
def test_parse_script_errors(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    argv: list[str],
    message: str,
):
    monkeypatch.chdir(write_script("", "hello").parent)
    with pytest.raises(SystemExit):
        parser.parse_args(argv)
    assert message in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("hello", "print()"),
        ("hello.py", "print()"),
        ("hello.PY", "print()"),
        ("hello.cgi", "# /// script\n# dependencies = []\n# ///\n"),
    ],
    ids=["no-extension", "py", "uppercase", "pep-723"],
)
def test_script_option_runs_python_scripts(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    content: str,
):
    path = write_script(content, name)
    monkeypatch.chdir(path.parent)
    scripts: list[str] = []
    monkeypatch.setattr(
        "conda_exec.execute.execute_script",
        lambda args, script_path: scripts.append(str(script_path)) or 0,
    )
    assert execute_run(parser.parse_args(["--script", name])) == 0
    assert scripts == [name]


def test_parse_lock_requires_existing_script(
    parser: ArgumentParser,
    capsys: pytest.CaptureFixture,
):
    with pytest.raises(SystemExit):
        parser.parse_args(["--lock", "ruff"])
    err = capsys.readouterr().err
    assert "--lock is only supported for existing script files" in err


def test_execute_run_invalid_tool_spec(
    parser: ArgumentParser,
    capsys: pytest.CaptureFixture,
):
    args = parser.parse_args(["./missing.py"])
    rc = execute_run(args)
    err = capsys.readouterr().err
    assert rc == 1
    assert "invalid match spec" in err
    assert "Traceback" not in err


def test_execute_run_strips_separator(
    parser: ArgumentParser,
    monkeypatch: pytest.MonkeyPatch,
):
    received_args: list[list[str]] = []
    monkeypatch.setattr(
        "conda_exec.run.run_in_prefix",
        lambda prefix, binary, args, **kw: (received_args.append(args), 0)[1],
    )
    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create",
        lambda *args: (__import__("pathlib").Path("/fake"), False),
    )
    monkeypatch.setattr(
        "conda_exec.binaries.find_binary",
        lambda prefix, name: __import__("pathlib").Path("/fake/bin/ruff"),
    )
    args = parser.parse_args(["ruff", "--", "--check", "."])
    rc = execute_run(args)
    assert rc == 0
    assert received_args[0] == ["--check", "."]


@pytest.mark.usefixtures("exec_home")
def test_execute_run_refresh_recreates_env(
    parser: ArgumentParser,
    solver_calls: list[dict],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr("conda_exec.binaries.find_binary", lambda prefix, name: prefix)
    monkeypatch.setattr("conda_exec.run.run_in_prefix", lambda *args, **kw: 0)

    for argv in (["ruff"], ["ruff"], ["--refresh", "ruff"]):
        assert execute_run(parser.parse_args(argv)) == 0
    assert len(solver_calls) == 2


def test_execute_run_binary_not_found(
    parser: ArgumentParser,
    capsys: pytest.CaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create",
        lambda *args: (__import__("pathlib").Path("/fake"), False),
    )
    monkeypatch.setattr("conda_exec.binaries.find_binary", lambda prefix, name: None)
    args = parser.parse_args(["ruff"])
    rc = execute_run(args)
    assert rc == 1
    err = capsys.readouterr().err
    assert "not found" in err
    assert "hint:" in err


def test_execute_run_passes_activate(
    parser: ArgumentParser,
    monkeypatch: pytest.MonkeyPatch,
):
    received_kwargs: list[dict] = []
    monkeypatch.setattr(
        "conda_exec.run.run_in_prefix",
        lambda prefix, binary, args, **kw: (received_kwargs.append(kw), 0)[1],
    )
    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create",
        lambda *args: (__import__("pathlib").Path("/fake"), False),
    )
    monkeypatch.setattr(
        "conda_exec.binaries.find_binary",
        lambda prefix, name: __import__("pathlib").Path("/fake/bin/ruff"),
    )
    args = parser.parse_args(["--activate", "ruff"])
    rc = execute_run(args)
    assert rc == 0
    assert received_kwargs[0]["activate"] is True


def test_execute_run_progress_on_cache_miss(
    parser: ArgumentParser,
    capsys: pytest.CaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create",
        lambda *args: (__import__("pathlib").Path("/fake"), True),
    )
    monkeypatch.setattr(
        "conda_exec.binaries.find_binary",
        lambda prefix, name: __import__("pathlib").Path("/fake/bin/ruff"),
    )
    monkeypatch.setattr(
        "conda_exec.run.run_in_prefix", lambda prefix, binary, args, **kw: 0
    )
    args = parser.parse_args(["ruff"])
    rc = execute_run(args)
    assert rc == 0
    err = capsys.readouterr().err
    assert "Creating environment for ruff..." in err
    assert "done" in err


def test_execute_run_no_progress_on_cache_hit(
    parser: ArgumentParser,
    capsys: pytest.CaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create",
        lambda *args: (__import__("pathlib").Path("/fake"), False),
    )
    monkeypatch.setattr(
        "conda_exec.binaries.find_binary",
        lambda prefix, name: __import__("pathlib").Path("/fake/bin/ruff"),
    )
    monkeypatch.setattr(
        "conda_exec.run.run_in_prefix", lambda prefix, binary, args, **kw: 0
    )
    args = parser.parse_args(["ruff"])
    rc = execute_run(args)
    assert rc == 0
    assert capsys.readouterr().err == ""


def test_execute_run_conda_exec_error(
    parser: ArgumentParser,
    capsys: pytest.CaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
):
    from conda_exec.exceptions import SolveError

    def fail_solve(*args):
        raise SolveError("ruff", "no candidates")

    monkeypatch.setattr("conda_exec.cache.CacheManager.get_or_create", fail_solve)
    args = parser.parse_args(["ruff"])
    rc = execute_run(args)
    assert rc == 1
    assert "no candidates" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("flag", "expected_warning"),
    [
        pytest.param(
            "--json",
            "--json is only used with --list",
            id="json-outside-list",
        ),
        pytest.param(
            "--dry-run",
            "--dry-run is only used with --clean",
            id="dry-run-outside-clean",
        ),
    ],
)
def test_execute_warns_misplaced_flag(
    parser: ArgumentParser,
    capsys: pytest.CaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    flag: str,
    expected_warning: str,
):
    monkeypatch.setattr("conda_exec.execute.execute_run", lambda args: 0)
    args = parser.parse_args([flag, "ruff"])
    execute(args)
    assert expected_warning in capsys.readouterr().err


def test_execute_run_with_specs_reach_solver(
    parser: ArgumentParser,
    monkeypatch: pytest.MonkeyPatch,
):
    received_specs: list[list[str]] = []

    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create",
        lambda self, key, specs, channels, refresh: (
            received_specs.append(specs),
            (__import__("pathlib").Path("/fake"), False),
        )[1],
    )
    monkeypatch.setattr(
        "conda_exec.binaries.find_binary",
        lambda prefix, name: __import__("pathlib").Path("/fake/bin/ruff"),
    )
    monkeypatch.setattr(
        "conda_exec.run.run_in_prefix", lambda prefix, binary, args, **kw: 0
    )
    args = parser.parse_args(["--with", "pytest", "--with", "python=3.12", "ruff"])
    rc = execute_run(args)
    assert rc == 0
    assert "ruff" in received_specs[0]
    assert "pytest" in received_specs[0]
    assert "python=3.12" in received_specs[0]


@pytest.mark.usefixtures("exec_home")
@pytest.mark.parametrize(
    ("argv", "specs", "key", "command"),
    [
        (["--spec", "ripgrep>=14", "rg"], ["ripgrep>=14"], "ripgrep--", "rg"),
        (
            ["--spec", "nodejs", "--spec", "git", "--with", "jq", "npx"],
            ["nodejs", "git", "jq"],
            "nodejs--",
            "npx",
        ),
        (["--spec", "rseqc", "bam_stat.py"], ["rseqc"], "rseqc--", "bam_stat.py"),
    ],
    ids=["other-name", "several-specs", "command-ending-in-py"],
)
def test_execute_run_spec_separates_packages_from_command(
    parser: ArgumentParser,
    solver_calls: list[dict],
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    specs: list[str],
    key: str,
    command: str,
):
    commands: list[str] = []
    monkeypatch.setattr(
        "conda_exec.binaries.find_binary",
        lambda prefix, name: commands.append(name) or prefix,
    )
    monkeypatch.setattr("conda_exec.run.run_in_prefix", lambda *args, **kw: 0)

    assert execute_run(parser.parse_args(argv)) == 0
    assert solver_calls[0]["specs"] == specs
    assert solver_calls[0]["key"].startswith(key)
    assert commands == [command]


def test_parse_spec_rejects_script_files(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    capsys: pytest.CaptureFixture,
):
    with pytest.raises(SystemExit):
        parser.parse_args(["--spec", "numpy", str(write_script("print()"))])
    assert "use --with" in capsys.readouterr().err


def test_execute_run_channels_reach_solver(
    parser: ArgumentParser,
    monkeypatch: pytest.MonkeyPatch,
):
    received_channels: list[list[str]] = []
    monkeypatch.setattr(
        "conda_exec.execute.context",
        SimpleNamespace(channels=["bioconda", "defaults"]),
    )

    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create",
        lambda self, key, specs, channels, refresh: (
            received_channels.append(channels),
            (__import__("pathlib").Path("/fake"), False),
        )[1],
    )
    monkeypatch.setattr(
        "conda_exec.binaries.find_binary",
        lambda prefix, name: __import__("pathlib").Path("/fake/bin/samtools"),
    )
    monkeypatch.setattr(
        "conda_exec.run.run_in_prefix", lambda prefix, binary, args, **kw: 0
    )
    args = parser.parse_args(["-c", "bioconda", "-c", "defaults", "samtools"])
    rc = execute_run(args)
    assert rc == 0
    assert received_channels[0] == ["bioconda", "defaults"]


def test_execute_run_uses_configured_channels_when_omitted(
    parser: ArgumentParser,
    monkeypatch: pytest.MonkeyPatch,
):
    received_channels: list[list[str]] = []
    configured = ["defaults", "https://repo.anaconda.com/pkgs/main"]
    monkeypatch.setattr(
        "conda_exec.execute.context",
        SimpleNamespace(channels=configured),
    )
    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.get_or_create",
        lambda self, key, specs, channels, refresh: (
            received_channels.append(channels),
            (__import__("pathlib").Path("/fake"), False),
        )[1],
    )
    monkeypatch.setattr(
        "conda_exec.binaries.find_binary",
        lambda prefix, name: __import__("pathlib").Path("/fake/bin/ruff"),
    )
    monkeypatch.setattr(
        "conda_exec.run.run_in_prefix", lambda prefix, binary, args, **kw: 0
    )

    rc = execute_run(parser.parse_args(["ruff"]))

    assert rc == 0
    assert received_channels == [configured]
