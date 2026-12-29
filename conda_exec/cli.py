"""CLI parser and dispatch for conda exec."""

from __future__ import annotations

from argparse import REMAINDER, Action
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from argparse import ArgumentParser, Namespace
    from collections.abc import Sequence

SCRIPT_EXTENSIONS = {".py", ".pyw"}
COMPLETION_ALIAS_CE = "ce"
COMPLETION_SOURCE_CACHED_TOOL = "cached_tool"
COMPLETION_TYPE_CHANNEL = "channel"
COMPLETION_TYPE_FILE = "file"
COMPLETION_TYPE_PACKAGE_SPEC = "package_spec"
CONDA_EXEC_HOME_ENV_VAR = "CONDA_EXEC_HOME"


def tool_looks_like_script(tool: str) -> bool:
    """Return whether a tool argument uses script-path syntax."""
    return (
        "/" in tool
        or "\\" in tool
        or any(tool.endswith(ext) for ext in SCRIPT_EXTENSIONS)
    )


def is_script_url(tool: str) -> bool:
    """Return whether a tool argument is the URL of a script."""
    return tool.lower().startswith(("https://", "http://"))


class ToolAction(Action):
    """Validate positional TOOL constraints that depend on earlier flags."""

    def __call__(
        self,
        parser: ArgumentParser,
        namespace: Namespace,
        values: str | Sequence[object] | None,
        option_string: str | None = None,
    ) -> None:
        if values is not None and not isinstance(values, str):
            parser.error("TOOL must be a single argument")

        if values is not None:
            if namespace.embed and not namespace.lock:
                parser.error("--embed requires --lock")
            is_file = (namespace.script or tool_looks_like_script(values)) and Path(
                values
            ).is_file()
            is_script = is_file or is_script_url(values)
            if namespace.script and not is_script:
                parser.error(f"script file not found: {values}")
            if namespace.specs and is_script:
                parser.error("--spec doesn't work with script files, use --with")
            if namespace.lock and not is_file:
                parser.error("--lock is only supported for existing script files")
        setattr(namespace, self.dest, values)


def configure_parser(parser: ArgumentParser) -> None:
    """Configure the argument parser for ``conda exec``."""
    from conda.cli.helpers import add_parser_channels

    setattr(parser, "completion_aliases", {COMPLETION_ALIAS_CE: ["exec"]})
    setattr(
        parser,
        "completion_runtime_sources",
        {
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
        },
    )

    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--list",
        action="store_true",
        default=False,
        dest="list_mode",
        help="List cached environments.",
    )
    mode.add_argument(
        "--clean",
        action="store_true",
        default=False,
        dest="clean_mode",
        help=(
            "Remove cached environments older than --older-than days "
            "(use --all to remove every cached environment)."
        ),
    )

    add_parser_channels(parser)
    channel_action = next(
        action for action in parser._actions if action.dest == "channel"
    )
    setattr(channel_action, "completion_type", COMPLETION_TYPE_CHANNEL)

    with_action = parser.add_argument(
        "--with",
        action="append",
        default=None,
        dest="with_specs",
        metavar="MATCHSPEC",
        help=(
            "Additional package to install in the ephemeral environment "
            "(repeatable, full match spec). "
            "Example: --with pytest --with 'python=3.12'"
        ),
    )
    setattr(with_action, "completion_type", COMPLETION_TYPE_PACKAGE_SPEC)
    spec_action = parser.add_argument(
        "--spec",
        action="append",
        default=None,
        dest="specs",
        metavar="MATCHSPEC",
        help=(
            "Package to install when TOOL is a command with another name "
            "(repeatable, full match spec). Example: --spec ripgrep rg"
        ),
    )
    setattr(spec_action, "completion_type", COMPLETION_TYPE_PACKAGE_SPEC)
    parser.add_argument(
        "--activate",
        action="store_true",
        default=False,
        help=(
            "Apply conda activation environment variables before running the tool "
            "(does not run activate.d shell scripts)."
        ),
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        default=False,
        help="Force re-creation of the cached environment.",
    )
    parser.add_argument(
        "--script",
        action="store_true",
        default=False,
        help="Treat TOOL as a script file. Experimental conda-script blocks need it.",
    )
    parser.add_argument(
        "--lock",
        action="store_true",
        default=False,
        help="Write or use lock data for a script environment.",
    )
    parser.add_argument(
        "--embed",
        action="store_true",
        default=False,
        help=(
            "Embed generated lock data in the script instead of writing a "
            "sidecar lockfile."
        ),
    )
    parser.add_argument(
        "--ignore-lock",
        action="store_true",
        default=False,
        help="Ignore discovered script lock data and solve from script metadata.",
    )
    parser.add_argument(
        "--platform",
        action="append",
        default=None,
        dest="lock_platforms",
        metavar="SUBDIR",
        help="Platform/subdir to include when writing lock data (repeatable).",
    )

    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        dest="json_output",
        help="Output as JSON (only with --list).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        default=False,
        dest="remove_all",
        help="Remove all cached environments, regardless of age (only with --clean).",
    )
    parser.add_argument(
        "--older-than",
        type=int,
        default=30,
        metavar="DAYS",
        help=(
            "Remove environments not used in this many days "
            "(default: 30, only with --clean)."
        ),
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="Show what would be removed without removing anything (--clean).",
    )
    parser.add_argument(
        "-y",
        "--yes",
        action="store_true",
        default=False,
        help="Skip confirmation prompt (only with --clean).",
    )

    tool_action = parser.add_argument(
        "tool",
        action=ToolAction,
        nargs="?",
        default=None,
        metavar="TOOL",
        help=(
            "Package to run, as a name or full matchspec (e.g. 'ruff' or 'ruff>=0.4')."
        ),
    )
    setattr(
        tool_action,
        "completion",
        {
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
        },
    )
    parser.add_argument(
        "tool_args",
        nargs=REMAINDER,
        metavar="ARGS",
        help="Arguments passed through to the tool.",
    )


def execute(args: Namespace) -> int:
    """Dispatch to the appropriate handler based on mode flags."""
    import sys

    if args.list_mode:
        from .list import execute_list

        return execute_list(args)

    if args.clean_mode:
        from .clean import execute_clean

        return execute_clean(args)

    if args.json_output:
        print(
            "conda exec: warning: --json is only used with --list",
            file=sys.stderr,
        )
    if args.dry_run:
        print(
            "conda exec: warning: --dry-run is only used with --clean",
            file=sys.stderr,
        )

    from .execute import execute_run

    rc = execute_run(args)
    if rc == 0:
        from .auto_clean import auto_clean_after_success

        auto_clean_after_success()
    return rc
