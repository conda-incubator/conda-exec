"""Execute a tool from an ephemeral conda environment."""

from __future__ import annotations

import hashlib
import os
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

from conda.base.context import context
from conda.core import prefix_data
from conda.exceptions import InvalidMatchSpec
from conda.models.match_spec import MatchSpec
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from rich.console import Console
from rich.markup import escape

from . import binaries, conda_script, entrypoint, run, script
from .cache import CacheManager
from .cli import SCRIPT_EXTENSIONS, is_script_url, tool_looks_like_script
from .exceptions import (
    BinaryNotFoundError,
    CondaExecError,
    CondaScriptError,
    InvalidToolMatchSpecError,
    PyPIDependencyError,
    PythonVersionError,
    ScriptLockError,
)

if TYPE_CHECKING:
    from argparse import Namespace

    from .lockfile import ScriptLockManager


def strip_tool_separator(args: Namespace) -> list[str]:
    """Extract tool args from parsed args, stripping a leading ``--``."""
    tool_args = args.tool_args or []
    if tool_args and tool_args[0] == "--":
        tool_args = tool_args[1:]
    return tool_args


def print_exec_error(exc: CondaExecError) -> None:
    """Print a CondaExecError with its hints to stderr."""
    console = Console(stderr=True, highlight=False)
    console.print(f"[bold red]conda exec:[/bold red] {escape(exc.error_message)}")
    for hint in exc.hints:
        console.print(f"  [bold cyan]hint:[/bold cyan] {escape(hint)}")


def print_created_message(label: str, start_time: float) -> None:
    """Print a creation timing message to stderr."""
    elapsed = time.monotonic() - start_time
    Console(stderr=True, highlight=False).print(
        f"[bold blue]Creating[/bold blue] environment for "
        f"[bold]{escape(label)}[/bold][dim]...[/dim] done "
        f"[dim]({elapsed:.1f}s)[/dim]",
    )


def execute_run(args: Namespace) -> int:
    """Execute a tool from an ephemeral conda environment."""
    tool = args.tool
    if not tool:
        print("conda exec: missing TOOL argument", file=sys.stderr)
        print("usage: conda exec [OPTIONS] TOOL [ARGS...]", file=sys.stderr)
        print("       conda exec --list", file=sys.stderr)
        print("       conda exec --clean", file=sys.stderr)
        return 2

    if is_script_url(tool):
        from .remote import download_script

        with tempfile.TemporaryDirectory(
            prefix="conda-exec-", ignore_cleanup_errors=True
        ) as directory:
            try:
                script_path = download_script(tool, Path(directory))
            except CondaExecError as exc:
                print_exec_error(exc)
                return 1
            conda_script_rc = execute_conda_script(args, script_path)
            if conda_script_rc is not None:
                return conda_script_rc
            return execute_script(args, script_path)

    script_path = Path(tool)
    looks_like_script = args.script or tool_looks_like_script(tool)
    # The suffix is only for a hint to use --script with files such as "hello.R".
    if (looks_like_script or script_path.suffix) and script_path.is_file():
        conda_script_rc = execute_conda_script(args, script_path)
        if conda_script_rc is not None:
            return conda_script_rc
        if looks_like_script:
            return execute_script(args, script_path)

    try:
        specs = (args.specs or [tool]) + (args.with_specs or [])
        try:
            name = MatchSpec(specs[0]).name
        except InvalidMatchSpec as exc:
            raise InvalidToolMatchSpecError(specs[0], str(exc)) from exc

        command = tool if args.specs else name
        channels = list(context.channels)
        tool_args = strip_tool_separator(args)

        cache = CacheManager()
        key = cache.cache_key(name, specs, channels)

        start_time = time.monotonic()
        prefix, created = cache.get_or_create(key, specs, channels, args.refresh)

        if created:
            print_created_message(name, start_time)

        binary = binaries.find_binary(prefix, command)
        if binary is None:
            raise BinaryNotFoundError(command)

        return run.run_in_prefix(prefix, binary, tool_args, activate=args.activate)

    except CondaExecError as exc:
        print_exec_error(exc)
        return 1


def check_requires_python(prefix: Path, requires_python: str) -> None:
    """Validate the resolved Python against requires-python (PEP 440)."""
    pd = prefix_data.PrefixData(prefix)
    python_rec = pd.get("python", None)
    if python_rec is None:
        return

    try:
        specifier = SpecifierSet(requires_python)
    except InvalidSpecifier:
        return

    if python_rec.version not in specifier:
        raise PythonVersionError(requires_python, python_rec.version)


def execute_conda_script(args: Namespace, script_path: Path) -> int | None:
    """Run a script from its ``conda-script`` block, or return None without one."""
    try:
        # Files without an extension can be Python scripts.
        is_python = script_path.suffix.lower() in {"", *SCRIPT_EXTENSIONS}
        block = conda_script.read_block(script_path, args.script and not is_python)
        if block is None:
            return None
        if not args.script:
            raise CondaScriptError(
                "support for conda-script is experimental",
                ["add --script to run this script"],
            )
        if args.lock:
            raise CondaScriptError("--lock doesn't work with conda-script")

        metadata = conda_script.parse_block(block)
        variables = {"SCRIPT": str(script_path.resolve()), "CACHE": ""}
        # Report syntax errors before installing anything.
        entrypoint.parse(metadata.entrypoint, variables)

        channels = metadata.channels + (args.channel or [])
        specs = metadata.specs + (args.with_specs or [])
        cache = CacheManager()
        key = cache.cache_key("script", specs, channels)

        start_time = time.monotonic()
        prefix, created = cache.get_or_create(key, specs, channels, args.refresh)

        if created:
            print_created_message("script", start_time)

        # Scripts can share an environment, so each one gets its own folder in it.
        # A script from a URL has another path in every run.
        source = args.tool if is_script_url(args.tool) else variables["SCRIPT"]
        script_id = hashlib.sha256(os.fsencode(source)).hexdigest()[:16]
        cache_dir = prefix / "conda-exec" / script_id / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        variables["CACHE"] = str(cache_dir)

        return entrypoint.run(
            entrypoint.parse(metadata.entrypoint, variables),
            strip_tool_separator(args),
            run.build_script_env(prefix),
        )

    except CondaExecError as exc:
        print_exec_error(exc)
        return 1


def execute_script(args: Namespace, script_path: Path) -> int:
    """Execute a Python script with PEP 723 inline metadata."""
    tool_args = strip_tool_separator(args)

    try:
        from .lockfile import LOCK_BLOCK_TYPE, ScriptLockManager

        blocks: dict[str, str] = {}
        if script_path.stat().st_size <= script.MAX_SCRIPT_SIZE:
            with script_path.open(encoding="utf-8") as source_file:
                blocks = script.extract_script_blocks(
                    source_file,
                    block_types=("script", LOCK_BLOCK_TYPE),
                    strict_block_types=("script",),
                )
        metadata = (
            script.parse_script_metadata_block(blocks["script"])
            if "script" in blocks
            else None
        )

        has_metadata = metadata is not None
        has_pypi_deps = bool(metadata and metadata.pypi_dependencies)
        cli_channels = list(args.channel or [])
        has_cli_extras = args.with_specs or cli_channels

        cache = CacheManager()
        locks = ScriptLockManager()
        input_digest = locks.input_digest(metadata, args.with_specs, cli_channels)

        locked_rc = run_existing_lock(
            args,
            script_path,
            metadata,
            cache,
            locks,
            embedded_lock_content=blocks.get(LOCK_BLOCK_TYPE),
            input_digest=input_digest,
            cli_channels=cli_channels,
        )
        if locked_rc is not None:
            return locked_rc

        if not has_metadata and not has_cli_extras:
            if args.lock:
                raise ScriptLockError(
                    "cannot generate lock data for a script without metadata",
                    hints=["add a PEP 723 '# /// script' block or pass --with"],
                )
            return run.run_command(
                [sys.executable, str(script_path.resolve()), *tool_args]
            )

        if has_pypi_deps:
            from .pypi import is_available

            if not is_available():
                raise PyPIDependencyError

        metadata_channels = list(metadata.conda_channels) if metadata else []
        channels = list(metadata_channels)
        if context.use_local and "local" not in channels:
            channels.insert(0, "local")
        if cli_channels:
            if metadata_channels:
                channels.extend(cli_channels)
            else:
                channels = list(context.channels)
        if not channels:
            channels = list(context.channels)

        if has_pypi_deps:
            from .pypi import PYPI_CHANNEL

            if PYPI_CHANNEL not in channels:
                channels.append(PYPI_CHANNEL)

        specs = list(metadata.conda_dependencies) if metadata else []
        if has_pypi_deps:
            specs.extend(metadata.pypi_dependencies)
        if args.with_specs:
            specs.extend(args.with_specs)

        requires_python = metadata.requires_python if metadata else None
        specs.append(f"python {requires_python}" if requires_python else "python")

        key = cache.cache_key("script", specs, channels)

        start_time = time.monotonic()
        prefix, created = cache.get_or_create(key, specs, channels, args.refresh)

        if created:
            print_created_message("script", start_time)

        if args.lock:
            lock_path = locks.default_sidecar_path(script_path)
            lock_content = locks.add_input_digest(
                locks.export_content(prefix, args.lock_platforms),
                input_digest,
            )
            if args.embed:
                locks.write_embedded(script_path, lock_content)
                lock_path = script_path
            else:
                lock_path = locks.write_sidecar(script_path, lock_content)
            Console(stderr=True, highlight=False, width=4096).print(
                f"Wrote lock data to [dim]{escape(str(lock_path))}[/dim]"
            )

        if metadata and metadata.requires_python:
            check_requires_python(prefix, metadata.requires_python)

        return run_python_script(prefix, script_path, tool_args, args.activate)

    except CondaExecError as exc:
        print_exec_error(exc)
        return 1


def run_existing_lock(
    args: Namespace,
    script_path: Path,
    metadata: script.ScriptMetadata | None,
    cache: CacheManager,
    locks: ScriptLockManager,
    embedded_lock_content: str | None,
    input_digest: str,
    cli_channels: list[str],
) -> int | None:
    """Run a script from existing lock data when that is the active fast path."""
    if args.ignore_lock or args.lock or args.refresh or args.with_specs or cli_channels:
        return None

    script_lock = locks.discover(
        script_path,
        embedded_content=embedded_lock_content,
        expected_input_digest=input_digest,
        scan_embedded=False,
    )
    if script_lock is None:
        return None

    try:
        start_time = time.monotonic()
        prefix, created = cache.get_or_create_from_lock(
            cache.script_lock_cache_key(script_lock.content),
            script_lock.content,
        )
        if created:
            print_created_message("locked script", start_time)
        if metadata and metadata.requires_python:
            check_requires_python(prefix, metadata.requires_python)
        return run_python_script(
            prefix,
            script_path,
            strip_tool_separator(args),
            args.activate,
        )
    except ScriptLockError as exc:
        if metadata is None:
            raise
        Console(stderr=True, highlight=False).print(
            "[bold yellow]conda exec: warning:[/bold yellow] ignoring unusable "
            f"{escape(script_lock.source)} lock data: {escape(exc.error_message)}"
        )
        return None


def run_python_script(
    prefix: Path,
    script_path: Path,
    args: list[str],
    activate: bool,
) -> int:
    """Run a script with the Python of its environment."""
    python = binaries.find_python(prefix)
    if python is None:
        print(
            "conda exec: python not found in script environment",
            file=sys.stderr,
        )
        return 1

    return run.run_in_prefix(
        prefix,
        python,
        [str(script_path.resolve()), *args],
        activate=activate,
    )
