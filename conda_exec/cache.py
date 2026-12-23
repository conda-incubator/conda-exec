"""Ephemeral environment cache management."""

from __future__ import annotations

import hashlib
import logging
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from conda.base.context import context
from conda.core import prefix_data
from conda.core.envs_manager import unregister_env
from conda.exceptions import CondaError
from conda.gateways.disk.delete import rm_rf
from conda.models.channel import Channel
from conda.models.match_spec import MatchSpec

from .exceptions import SolveError, SolverNotAvailableError

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from .script import ScriptMetadata

log = logging.getLogger(__name__)

MAX_ENV_NAME_LEN = 200
COMPLETE_MARKER = ".conda-exec-complete"

SAFE_TOOL_RE = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9_.+-]*$")
SAFE_KEY_RE = re.compile(r"^[a-zA-Z0-9_][a-zA-Z0-9_.+-]*--[0-9a-f]+$")


@dataclass(frozen=True)
class CacheEntry:
    """Metadata for a cached tool environment."""

    key: str
    tool: str
    prefix: Path
    created: datetime | None
    last_modified: datetime | None
    size: int
    package_count: int


@dataclass(frozen=True)
class CacheRemovalResult:
    """Summary of removed cached environments."""

    removed_count: int
    total_size: int
    removed_keys: list[str]


class CacheManager:
    """Manages cached conda environments for ephemeral tool execution."""

    def __init__(self, envs_dir: Path | None = None) -> None:
        if envs_dir is None:
            from .paths import envs_dir as _default_envs_dir

            envs_dir = _default_envs_dir()
        self.envs_dir = envs_dir

    def get_or_create(
        self,
        key: str,
        specs: list[str],
        channels: list[str],
    ) -> tuple[Path, bool]:
        """Return a cached prefix and whether it was newly created."""
        return self.find_or_install(
            key, lambda prefix: self.create(prefix, specs, channels)
        )

    def get_or_create_from_lock(self, key: str, lock_content: str) -> tuple[Path, bool]:
        """Return a cached prefix from lock data and whether it was newly created."""
        from .lockfile import ScriptLockManager

        return self.find_or_install(
            key,
            lambda prefix: ScriptLockManager().create_environment(prefix, lock_content),
        )

    def installed(self, key: str) -> list[Path]:
        """Return the completely installed prefixes for a cache key."""
        markers = self.envs_dir.glob(f"{self.prefix_for(key).name}*/{COMPLETE_MARKER}")
        return sorted(marker.parent for marker in markers)

    def find_or_install(
        self, key: str, install: Callable[[Path], None]
    ) -> tuple[Path, bool]:
        """Return the prefix for a cache key and whether it was newly installed.

        conda writes the prefix path into installed files, so a prefix can't be
        renamed. Each install gets its own directory instead, and a marker file
        once it is complete.
        """
        if prefixes := self.installed(key):
            self.touch(prefixes[0])
            return prefixes[0], False

        prefix = self.prefix_for(key + secrets.token_hex(4))
        prefix.mkdir(parents=True)
        try:
            install(prefix)
            if prefixes := self.installed(key):
                # Another process installed the same environment in the meantime.
                rm_rf(prefix)
                return prefixes[0], False
            (prefix / COMPLETE_MARKER).touch()
        except BaseException:
            rm_rf(prefix)
            raise
        return prefix, True

    def create(self, prefix: Path, specs: list[str], channels: list[str]) -> None:
        """Install specs into a prefix via conda's solver."""
        solver_backend = context.plugin_manager.get_cached_solver_backend(None)
        if solver_backend is None:
            raise SolverNotAvailableError

        tool = prefix.name.rsplit("--", 1)[0]

        try:
            channel_objs = [Channel(c) for c in channels]
            match_specs = [MatchSpec(s) for s in specs]

            solver = solver_backend(
                str(prefix),
                channel_objs,
                context.subdirs,
                specs_to_add=match_specs,
            )
            transaction = solver.solve_for_transaction()
        # SystemExit: some solver backends call sys.exit() on failure
        except (CondaError, SystemExit) as exc:
            raise SolveError(tool, str(exc)) from exc

        try:
            transaction.download_and_extract()
            # Keep cached environments out of `conda env list`.
            with context._override("register_envs", False):
                transaction.execute()
        except CondaError as exc:
            raise SolveError(tool, str(exc)) from exc

    def remove_all(self, key: str) -> None:
        """Remove every completely installed environment for a cache key."""
        for prefix in self.installed(key):
            self.remove(prefix.name)

    def remove(self, key: str) -> None:
        """Remove a cached environment."""
        prefix = self.prefix_for(key)
        if prefix.exists():
            unregister_env(str(prefix))
            prefix_data.PrefixData._cache_.clear()
            rm_rf(prefix)

    def list_cached(self) -> list[CacheEntry]:
        """Enumerate all cached environments with metadata."""
        if not self.envs_dir.is_dir():
            return []

        entries = []
        for path in sorted(self.envs_dir.iterdir()):
            if not path.is_dir() or "--" not in path.name:
                continue
            pd = prefix_data.PrefixData(path)
            if not pd.is_environment():
                continue

            tool = path.name.rsplit("--", 1)[0]
            package_count = len(list(pd.iter_records()))

            entries.append(
                CacheEntry(
                    key=path.name,
                    tool=tool,
                    prefix=path,
                    created=pd.created,
                    last_modified=pd.last_modified,
                    size=pd.size(),
                    package_count=package_count,
                )
            )
        return entries

    def cleanup_candidates(
        self,
        entries: list[CacheEntry],
        *,
        older_than_days: int,
        remove_all: bool = False,
        tool: str | None = None,
    ) -> list[CacheEntry]:
        """Return cached environments matching cleanup criteria."""
        to_remove = []
        now = datetime.now(tz=timezone.utc)

        for entry in entries:
            if tool and entry.tool != tool:
                continue
            if remove_all:
                to_remove.append(entry)
            elif entry.last_modified:
                age_days = (now - entry.last_modified).total_seconds() / 86400
                if age_days > older_than_days:
                    to_remove.append(entry)

        return to_remove

    def remove_entries(self, entries: list[CacheEntry]) -> CacheRemovalResult:
        """Remove cached environments and return a summary."""
        total_size = sum(entry.size for entry in entries)
        removed_keys = []

        for entry in entries:
            self.remove(entry.key)
            removed_keys.append(entry.key)

        return CacheRemovalResult(
            removed_count=len(removed_keys),
            total_size=total_size,
            removed_keys=removed_keys,
        )

    def cache_key(self, tool: str, specs: list[str], channels: list[str]) -> str:
        """Compute a deterministic cache key for a set of specs and channels.

        Returns ``{tool}--{hash}`` where hash is the first 16 hex characters
        of the SHA-256 of the sorted, normalized spec list and channel list.
        """
        if not tool:
            raise ValueError("tool name cannot be empty")
        if len(tool) > 128:
            raise ValueError(f"tool name too long: {len(tool)} characters")
        if not SAFE_TOOL_RE.match(tool):
            raise ValueError(
                f"invalid tool name: {tool!r} "
                "(must contain only alphanumeric, dash, dot, plus, underscore)"
            )
        normalized = sorted(str(MatchSpec(spec)) for spec in specs)
        blob = "|".join(normalized) + "||" + "|".join(sorted(channels))
        key_hash = hashlib.sha256(blob.encode()).hexdigest()[:16]
        return f"{tool}--{key_hash}"

    def prefix_for(self, key: str) -> Path:
        if len(key) > MAX_ENV_NAME_LEN:
            raise ValueError(f"cache key too long: {len(key)} > {MAX_ENV_NAME_LEN}")
        if not SAFE_KEY_RE.match(key):
            raise ValueError(f"invalid cache key: {key!r}")
        prefix = self.envs_dir / key
        resolved = prefix.resolve()
        if not resolved.is_relative_to(self.envs_dir.resolve()):
            raise ValueError(f"cache key escapes envs directory: {key!r}")
        return prefix

    def script_cache_key(self, metadata: ScriptMetadata) -> str:
        """Compute a deterministic cache key for script metadata.

        Returns ``script--{hash}`` where hash is the first 16 hex
        characters of the SHA-256 of all dependency information.
        """
        parts = [
            "|".join(sorted(metadata.conda_dependencies)),
            "|".join(sorted(metadata.pypi_dependencies)),
            "|".join(sorted(metadata.conda_channels)),
            metadata.requires_python or "",
        ]
        blob = "||".join(parts)
        key_hash = hashlib.sha256(blob.encode()).hexdigest()[:16]
        return f"script--{key_hash}"

    def script_lock_cache_key(self, lock_content: str) -> str:
        """Compute a deterministic cache key for script lock data."""
        key_hash = hashlib.sha256(lock_content.encode()).hexdigest()[:16]
        return f"script--{key_hash}"

    def touch(self, prefix: Path) -> None:
        """Update the history file mtime for staleness tracking.

        Skips the update if the file was touched within the last hour.
        """
        try:
            history = prefix / "conda-meta" / "history"
            if time.time() - history.stat().st_mtime < 3600:
                return
            history.touch()
        except FileNotFoundError:
            pass
