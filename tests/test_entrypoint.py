"""Tests for conda_exec.entrypoint."""

from __future__ import annotations

import os
import sys

import pytest

from conda_exec import entrypoint
from conda_exec.exceptions import CondaScriptError

VARIABLES = {"PY": sys.executable, "SCRIPT": "/my dir/main.c"}


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    """Record the arguments of the commands instead of running them."""
    commands: list[list[str]] = []
    monkeypatch.setattr(
        "conda_exec.entrypoint.run_command",
        lambda argv, env: commands.append(argv[1:]) or 0,
    )
    return commands


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("a  b", ["a", "b"]),
        ("'a b' \"c d\"", ["a b", "c d"]),
        ("'' \"\"", ["", ""]),
        ("a'b'\"c\"d", ["abcd"]),
        ("${SCRIPT}", ["/my dir/main.c"]),
        ("-o=${SCRIPT}.o", ["-o=/my dir/main.c.o"]),
        ("\"${SCRIPT}\" '${SCRIPT}'", ["/my dir/main.c", "${SCRIPT}"]),
        (r"C:\new\dir", [r"C:\new\dir"]),
        ("$(${PY} -c 'print(\"a  b\")')", ["a", "b"]),
        ('"$(${PY} -c \'print("a  b")\')"', ["a  b"]),
        ("-I$(${PY} -c 'print(\"a b\")')/x", ["-Ia", "b/x"]),
        ("$(${PY} -c '') x", ["x"]),
        ("\"$(${PY} -c '')\" x", ["", "x"]),
        ("$(${PY} -c 'print(1)' && ${PY} -c 'print(2)')", ["1", "2"]),
        ("$(${PY} -c \"print('$(${PY} -c 'print(3)')')\")", ["3"]),
    ],
)
def test_entrypoint_arguments(ran: list[list[str]], text: str, expected: list[str]):
    commands = entrypoint.parse("${PY} " + text, VARIABLES)
    assert entrypoint.run(commands, [], dict(os.environ)) == 0
    assert ran == [expected]


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a | b", "unsupported syntax"),
        ("a; b", "unsupported syntax"),
        ("a > b", "unsupported syntax"),
        ("a & b", "unsupported syntax"),
        ("`a`", "unsupported syntax"),
        ("a $HOME", "unsupported syntax"),
        ("a 'b", "unsupported syntax"),
        ('a "b', "quote"),
        ("a ${HOME}", "unknown variable 'HOME'"),
        ("a $(b", "without a ')'"),
        ("a)", "without a '$('"),
        ("&& a", "no command before"),
        ("a &&", "empty command"),
        ("", "empty command"),
        ("a $()", "no command before ')'"),
    ],
)
def test_entrypoint_rejects_syntax(text: str, message: str):
    with pytest.raises(CondaScriptError) as exc:
        entrypoint.parse(text, VARIABLES)
    assert message in exc.value.error_message


def test_entrypoint_adds_arguments_to_last_command(ran: list[list[str]]):
    commands = entrypoint.parse("${PY} build && ${PY} run", VARIABLES)
    assert entrypoint.run(commands, ["--fast", "a b"], dict(os.environ)) == 0
    assert ran == [["build"], ["run", "--fast", "a b"]]


def test_entrypoint_stops_at_failing_command():
    commands = entrypoint.parse(
        "${PY} -c 'raise SystemExit(3)' && ${PY} -c 'raise SystemExit(4)'", VARIABLES
    )
    assert entrypoint.run(commands, [], dict(os.environ)) == 3


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("${PY} $(${PY} -c 'raise SystemExit(3)')", "exit code 3"),
        ("no-such-command", "command not found: no-such-command"),
    ],
)
def test_entrypoint_fails(ran: list[list[str]], text: str, message: str):
    with pytest.raises(CondaScriptError) as exc:
        entrypoint.run(entrypoint.parse(text, VARIABLES), [], dict(os.environ))
    assert message in exc.value.error_message
    assert ran == []
