"""Run the ``entrypoint`` of a conda-script without a system shell.

The syntax has quotes, ``${VAR}``, ``$(command)`` and ``&&``, and nothing else.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .binaries import find_program
from .exceptions import CondaScriptError
from .run import run_command

if TYPE_CHECKING:
    from typing import TypeAlias

TOKEN_RE = re.compile(
    r"""(?P<space>\s+)|(?P<and>&&)|(?P<close>\))|(?P<quote>")|'(?P<single>[^']*)'"""
    r"""|\$\{(?P<variable>\w+)\}|(?P<open>\$\()|(?P<text>[^\s&|;<>`'"$)]+)"""
)
QUOTED_TOKEN_RE = re.compile(
    r"""(?P<quote>")|\$\{(?P<variable>\w+)\}|(?P<open>\$\()|(?P<text>[^"$]+)"""
)


@dataclass(frozen=True)
class Substitution:
    """A ``$(command)`` whose output becomes part of a word."""

    commands: Commands
    quoted: bool


# A word is a list of parts. An empty string in it marks a quoted part, because
# quotes make an argument even if there is nothing in them.
Word: TypeAlias = "list[str | Substitution]"
Commands: TypeAlias = "list[list[Word]]"


def parse(text: str, variables: dict[str, str]) -> Commands:
    """Split an entrypoint into commands, with variables already filled in."""
    commands, end = parse_commands(text, 0, variables)
    if end < len(text):
        raise CondaScriptError("the entrypoint has a ')' without a '$('")
    return commands


def parse_commands(
    text: str, position: int, variables: dict[str, str]
) -> tuple[Commands, int]:
    """Parse commands up to the end or a closing parenthesis."""
    commands: Commands = [[]]
    word: Word | None = None
    quoted = False
    while position < len(text):
        match = (QUOTED_TOKEN_RE if quoted else TOKEN_RE).match(text, position)
        if match is None:
            raise CondaScriptError(
                f"the entrypoint has unsupported syntax at {text[position:]!r}",
                ["it can only use quotes, ${VAR}, $(command) and &&"],
            )
        kind, value = match.lastgroup, match[match.lastgroup or 0]
        if kind == "close":
            break
        position = match.end()
        if kind == "space":
            word = None
            continue
        if kind == "and":
            if not commands[-1]:
                raise CondaScriptError("the entrypoint has no command before '&&'")
            commands.append([])
            word = None
            continue

        if word is None:
            word = []
            commands[-1].append(word)
        if kind == "quote":
            quoted = not quoted
            word.append("")
        elif kind == "variable":
            if value not in variables:
                raise CondaScriptError(
                    f"the entrypoint uses an unknown variable '{value}'",
                    [f"it can use: {', '.join(variables)}"],
                )
            word.append(variables[value])
        elif kind == "open":
            inner, position = parse_commands(text, position, variables)
            if position == len(text):
                raise CondaScriptError("the entrypoint has a '$(' without a ')'")
            position += 1
            word.append(Substitution(inner, quoted))
        else:
            word.append(value)

    if quoted:
        raise CondaScriptError("the entrypoint has a quote that isn't closed")
    if not commands[-1]:
        raise CondaScriptError("the entrypoint has an empty command")
    return commands, position


def run(commands: Commands, args: list[str], env: dict[str, str]) -> int:
    """Run commands until one fails, with ``args`` added to the last one."""
    for number, words in enumerate(commands, start=1):
        argv = expand(words, env)
        if not argv:
            continue
        if number == len(commands):
            argv += args
        if returncode := run_command(argv, env):
            return returncode
    return 0


def capture(commands: Commands, env: dict[str, str]) -> str:
    """Return the output of the commands in a ``$(command)``."""
    output = ""
    for words in commands:
        if argv := expand(words, env):
            result = subprocess.run(  # noqa: S603
                argv,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                encoding="utf-8",
                errors="replace",
            )
            if result.returncode:
                raise CondaScriptError(
                    f"'{argv[0]}' failed with exit code {result.returncode}"
                )
            output += result.stdout
    return output.removesuffix("\n")


def expand(words: list[Word], env: dict[str, str]) -> list[str]:
    """Return the arguments of a command, with the full path of its program."""
    argv: list[str] = []
    for word in words:
        fields = [""]
        for part in word:
            if isinstance(part, str):
                fields[-1] += part
                continue
            output = capture(part.commands, env)
            first, *others = [output] if part.quoted else re.split(r"\s+", output)
            fields[-1] += first
            fields += others
        argv += [field for field in fields if field] or [""] * ("" in word)

    if argv:
        program = find_program(argv[0], env.get("PATH", ""))
        if program is None:
            raise CondaScriptError(
                f"command not found: {argv[0]}",
                ["add the package that provides it to the script's dependencies"],
            )
        argv[0] = program
    return argv
