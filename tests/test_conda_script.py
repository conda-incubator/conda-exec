"""Tests for conda_exec.conda_script and running scripts with it."""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from conda_exec.conda_script import parse_block, read_block
from conda_exec.exceptions import CondaScriptError
from conda_exec.execute import execute_run

if TYPE_CHECKING:
    from argparse import ArgumentParser
    from collections.abc import Callable

PYTHON = Path(sys.executable).as_posix()
HEADER = 'channels = ["conda-forge"]\nentrypoint = "run ${SCRIPT}"\n'
SCRIPT = f"""\
// /// conda-script
// channels = ["conda-forge"]
// entrypoint = "'{PYTHON}' -c 'import sys; print(sys.argv)' ${{CACHE}}"
//
// [dependencies]
// zlib = "1.*"
// /// end-conda-script
int main(void) {{ return 0; }}
"""


@pytest.fixture
def use_context(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Factory that sets the platform and solver for parsing a block."""

    def set_context(subdir: str = "linux-64", solver: str = "rattler") -> None:
        monkeypatch.setattr(
            "conda_exec.conda_script.context",
            SimpleNamespace(subdir=subdir, solver=solver),
        )

    set_context()
    return set_context


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
@pytest.mark.parametrize("prefix", ["# ", "// ", "-- ", "! ", ";;"])
def test_read_block_accepts_any_comment_prefix(
    tmp_path: Path, prefix: str, encoding: str
):
    lines = ["/// conda-script", "a = 1", "", "b = 2", "/// end-conda-script"]
    path = tmp_path / "script"
    path.write_text(
        "\n".join((prefix + line).rstrip() for line in lines), encoding=encoding
    )
    assert read_block(path) == "a = 1\n\nb = 2"


@pytest.mark.parametrize(
    "content",
    ["print('hello')\n", 'x = "# /// conda-script"\n', "REM /// conda-script\n"],
    ids=["no-block", "inside-code", "prefix-with-letters"],
)
def test_read_block_without_block(write_script: Callable[..., Path], content: str):
    assert read_block(write_script(content)) is None


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("# /// conda-script\n# a = 1\n", "line 3 must start with '# '"),
        ("# /// conda-script\na = 1\n", "line 2 must start with '# '"),
        (SCRIPT + SCRIPT, "only have one"),
        (SCRIPT + "# /// script\n# ///\n", "PEP 723"),
    ],
    ids=["unterminated", "other-prefix", "two-blocks", "pep-723"],
)
def test_read_block_errors(
    write_script: Callable[..., Path], content: str, message: str
):
    with pytest.raises(CondaScriptError) as exc:
        read_block(write_script(content))
    assert message in exc.value.error_message


@pytest.mark.usefixtures("use_context")
@pytest.mark.parametrize(
    ("dependency", "spec"),
    [
        ('gcc = "*"', "gcc"),
        ('python = "3.13.*"', "python=3.13"),
        ('pytorch = { version = ">=2.4", build = "*cuda*" }', "build=*cuda*"),
        ('gcc = { version = "*", when = "__unix" }', "gcc[when=__unix]"),
        ('gcc = {\n  version = "*",\n  when = "__win",\n}', "gcc[when=__win]"),
        ('rich = { extras = ["test"] }', "extras=['test']"),
        ('six = { url = "https://example.com/six-1-0.conda" }', "six[url=https://"),
    ],
    ids=["any", "version", "build", "when", "multi-line", "extras", "url"],
)
def test_parse_block_dependencies(dependency: str, spec: str):
    (result,) = parse_block(f"{HEADER}[dependencies]\n{dependency}\n").specs
    assert spec in result


@pytest.mark.parametrize(
    ("subdir", "expected"),
    [
        ("linux-64", "exact"),
        ("linux-aarch64", "family"),
        ("osx-arm64", "unix"),
        ("win-64", "win"),
    ],
)
def test_parse_block_picks_most_specific_entrypoint(
    use_context: Callable[..., None], subdir: str, expected: str
):
    use_context(subdir=subdir)
    metadata = parse_block(
        "channels = []\n[entrypoint]\n"
        'unix = "unix"\nwin = "win"\nlinux = "family"\nlinux-64 = "exact"\n'
    )
    assert metadata.entrypoint == expected


@pytest.mark.parametrize(
    ("toml", "message"),
    [
        ('entrypoint = "a"', "'channels'"),
        ("channels = []", "'entrypoint'"),
        ('channels = []\nentrypoint = { win = "a" }', "no entrypoint for linux-64"),
        (HEADER + "dependancies = 1", "unknown keys: dependancies"),
        (HEADER + "dependencies = []", "'dependencies' must be a table"),
        (HEADER + "[dependencies]\npython = 3.13", "string or a table"),
        (HEADER + '[dependencies]\nx = ""', "invalid 'version'"),
        (HEADER + '[dependencies]\nx = { version = ["1"] }', "invalid 'version'"),
        (HEADER + '[dependencies]\nx = ">>1"', "is invalid"),
        (HEADER + '[dependencies]\nx = { subdir = "noarch" }', "keys: subdir"),
        (HEADER + '[dependencies]\nx = { build-number = "1" }', "keys: build-number"),
    ],
)
def test_parse_block_errors(use_context: Callable[..., None], toml: str, message: str):
    with pytest.raises(CondaScriptError) as exc:
        parse_block(toml)
    assert message in exc.value.error_message


@pytest.mark.parametrize("key", ['when = "__win"', 'extras = ["a"]', 'flags = ["a"]'])
def test_parse_block_rejects_keys_the_solver_ignores(
    use_context: Callable[..., None], key: str
):
    use_context(solver="libmamba")
    with pytest.raises(CondaScriptError) as exc:
        parse_block(f"{HEADER}[dependencies]\nx = {{ {key} }}")
    assert "rattler" in exc.value.hints[0]


@pytest.mark.usefixtures("exec_home")
def test_conda_script_runs_entrypoint(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    solver_calls: list[dict],
    capfd: pytest.CaptureFixture,
):
    scripts = [str(write_script(SCRIPT, name)) for name in ("a.c", "hello")]
    outputs = []
    for script in (*scripts, scripts[0]):
        argv = ["--script", "--with", "jq", "-c", "bioconda", script, "x y"]
        assert execute_run(parser.parse_args(argv)) == 0
        outputs.append(capfd.readouterr().out)

    assert len(solver_calls) == 1
    assert solver_calls[0]["specs"] == ["zlib=1", "jq"]
    assert solver_calls[0]["channels"] == ["conda-forge", "bioconda"]
    assert all("'x y']" in output for output in outputs)
    assert outputs[0] == outputs[2] != outputs[1]


@pytest.mark.skipif(sys.platform != "win32", reason="needs cmd.exe")
@pytest.mark.usefixtures("exec_home", "solver_calls")
def test_conda_script_runs_batch_file(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    capfd: pytest.CaptureFixture,
):
    script = write_script(
        "@echo off\n"
        ":: /// conda-script\n"
        ':: channels = ["conda-forge"]\n'
        ':: entrypoint = "${SCRIPT}"\n'
        ":: /// end-conda-script\n"
        "echo Hello %1\n",
        "hello world.bat",
    )
    assert execute_run(parser.parse_args(["--script", str(script), "x y"])) == 0
    assert 'Hello "x y"' in capfd.readouterr().out


@pytest.mark.parametrize(
    ("argv", "content", "message"),
    [
        (["main.c"], SCRIPT, "add --script"),
        (["--script", "--lock", "main.c"], SCRIPT, "--lock doesn't work"),
        (
            ["--script", "main.c"],
            SCRIPT.replace("${CACHE}", "| cat"),
            "unsupported syntax",
        ),
        (["--script", "main.c"], "int main;\n", "add a conda-script block"),
        (["--script", "main.c"], "REM /// conda-script\n", "letters or digits"),
    ],
    ids=["not-enabled", "lock", "entrypoint-syntax", "no-block", "letters-in-prefix"],
)
def test_conda_script_fails_before_installing(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    solver_calls: list[dict],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
    argv: list[str],
    content: str,
    message: str,
):
    monkeypatch.chdir(write_script(content, "main.c").parent)
    assert execute_run(parser.parse_args(argv)) == 1
    assert message in capsys.readouterr().err
    assert solver_calls == []


@pytest.mark.usefixtures("exec_home")
def test_file_without_extension_does_not_hide_tool(
    parser: ArgumentParser,
    write_script: Callable[..., Path],
    solver_calls: list[dict],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.chdir(write_script(SCRIPT, "ruff").parent)
    execute_run(parser.parse_args(["ruff"]))
    assert solver_calls[0]["specs"] == ["ruff"]
