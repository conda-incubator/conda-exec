"""Metadata of ``conda-script`` blocks, for scripts in any language.

Implements the draft at https://github.com/prefix-dev/pixi/issues/3751.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from conda.base.context import context
from conda.exceptions import CondaError
from conda.models.match_spec import MatchSpec

from .exceptions import CondaScriptError
from .script import MAX_SCRIPT_SIZE, load_toml

if TYPE_CHECKING:
    from pathlib import Path
    from typing import Any

OPENING_RE = re.compile(r"([\W_]+)/// conda-script\s*")
KEYS = {"channels", "dependencies", "entrypoint", "tool"}
# conda's solvers silently ignore the draft's build-number and subdir.
SPEC_KEYS = {"version", "build", "channel", "url", "md5", "sha256"}
RATTLER_SPEC_KEYS = {"when", "extras", "flags"}
LIST_SPEC_KEYS = {"extras", "flags"}


@dataclass(frozen=True)
class CondaScriptMetadata:
    """What a script needs and how to run it on the current platform."""

    channels: list[str]
    specs: list[str]
    entrypoint: str


def read_block(path: Path) -> str | None:
    """Return the TOML of a file's ``conda-script`` block, or None without one."""
    if path.stat().st_size > MAX_SCRIPT_SIZE:
        return None

    lines = path.read_text(encoding="utf-8-sig", errors="replace").split("\n")
    openings = [
        (number, match[1])
        for number, line in enumerate(lines, start=1)
        if (match := OPENING_RE.fullmatch(line))
    ]
    if not openings:
        return None
    if len(openings) > 1:
        raise CondaScriptError("a file can only have one conda-script block")
    if any(line.rstrip() == "# /// script" for line in lines):
        raise CondaScriptError("a file can't have a PEP 723 block as well")

    start, prefix = openings[0]
    closing = f"{prefix}/// end-conda-script"
    toml_lines: list[str] = []
    for line in lines[start:]:
        if line.rstrip() == closing:
            return "\n".join(toml_lines)
        if line.rstrip() != prefix.rstrip() and not line.startswith(prefix):
            break
        toml_lines.append(line[len(prefix) :])
    raise CondaScriptError(
        f"line {start + len(toml_lines) + 1} must start with {prefix!r}, "
        f"or end the block with {closing!r}"
    )


def parse_block(toml_str: str) -> CondaScriptMetadata:
    """Parse the TOML of a ``conda-script`` block for the current platform."""
    data = load_toml(toml_str)
    if unknown := data.keys() - KEYS:
        raise CondaScriptError(f"unknown keys: {', '.join(sorted(unknown))}")

    channels = data.get("channels")
    if not isinstance(channels, list) or not all(isinstance(c, str) for c in channels):
        raise CondaScriptError("'channels' must be a list of strings")

    entrypoint = data.get("entrypoint")
    if isinstance(entrypoint, dict):
        family = context.subdir.split("-")[0]
        platforms = [context.subdir, family, "win" if family == "win" else "unix"]
        entrypoint = next((entrypoint[p] for p in platforms if p in entrypoint), None)
        if entrypoint is None:
            raise CondaScriptError(f"there is no entrypoint for {context.subdir}")
    if not isinstance(entrypoint, str):
        raise CondaScriptError("'entrypoint' must be a string or a table of strings")

    dependencies = data.get("dependencies", {})
    if not isinstance(dependencies, dict):
        raise CondaScriptError("'dependencies' must be a table")
    specs = [build_spec(name, value) for name, value in dependencies.items()]
    return CondaScriptMetadata(channels, specs, entrypoint)


def build_spec(name: str, value: Any) -> str:
    """Turn an entry of the ``dependencies`` table into a match spec."""
    fields = {"version": value} if isinstance(value, str) else value
    if not isinstance(fields, dict):
        raise CondaScriptError(f"dependency '{name}' must be a string or a table")

    supported = SPEC_KEYS
    if context.solver == "rattler":
        supported = SPEC_KEYS | RATTLER_SPEC_KEYS
    if unsupported := fields.keys() - supported:
        raise CondaScriptError(
            f"dependency '{name}' uses unsupported keys: "
            f"{', '.join(sorted(unsupported))}",
            ["'when', 'extras' and 'flags' need conda's rattler solver"]
            if unsupported & RATTLER_SPEC_KEYS
            else None,
        )
    for key, field in fields.items():
        if not field or not isinstance(field, list if key in LIST_SPEC_KEYS else str):
            raise CondaScriptError(f"dependency '{name}' has an invalid '{key}'")
    try:
        return str(MatchSpec(name=name, **fields))
    except CondaError as exc:
        raise CondaScriptError(f"dependency '{name}' is invalid: {exc}") from exc
