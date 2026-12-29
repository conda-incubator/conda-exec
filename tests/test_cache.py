"""Tests for conda_exec.cache."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from conda.base.context import context
from conda.exceptions import PackagesNotFoundError

from conda_exec.cache import CacheManager
from conda_exec.exceptions import SolveError, SolverNotAvailableError

if TYPE_CHECKING:
    from collections.abc import Callable

    from conda_exec.cache import CacheEntry


def test_cache_manager_default_envs_dir(exec_home: Path):
    cm = CacheManager()
    assert cm.envs_dir == exec_home / "envs"


def test_cache_manager_custom_envs_dir(tmp_path: Path):
    custom = tmp_path / "custom"
    cm = CacheManager(envs_dir=custom)
    assert cm.envs_dir == custom


def test_remove_nonexistent(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    cm.remove("ruff--abcd1234")


def test_get_or_create_uses_cache(
    exec_home: Path,
    solver_calls: list[dict],
):
    cm = CacheManager()
    key = "ruff--abcdef01"

    prefix1, created1 = cm.get_or_create(key, ["ruff"], ["conda-forge"])
    assert created1 is True
    assert len(solver_calls) == 1

    prefix2, created2 = cm.get_or_create(key, ["ruff"], ["conda-forge"])
    assert created2 is False
    assert len(solver_calls) == 1
    assert prefix1 == prefix2


def test_find_or_install_keeps_stdout_for_the_tool(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    CacheManager(envs_dir=tmp_path).find_or_install(
        "ruff--abcdef01", lambda prefix: print("Solving environment")
    )

    assert capsys.readouterr() == ("", "Solving environment\n")


def test_get_or_create_creates_on_miss(
    exec_home: Path,
    solver_calls: list[dict],
):
    cm = CacheManager()
    prefix, created = cm.get_or_create("ruff--abcdef01", ["ruff"], ["conda-forge"])
    assert created is True
    assert prefix.is_dir()
    assert (prefix / "conda-meta").is_dir()
    assert solver_calls[0]["specs"] == ["ruff"]


def test_list_cached_empty(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    assert cm.list_cached() == []


def test_list_cached_nonexistent_dir(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path / "nonexistent")
    assert cm.list_cached() == []


def test_touch_updates_history_mtime(tmp_path: Path):
    import os

    prefix = tmp_path / "envs" / "ruff--abcd1234"
    (prefix / "conda-meta").mkdir(parents=True)
    history = prefix / "conda-meta" / "history"
    history.write_text("initial\n")

    old_time = 1_000_000.0
    os.utime(history, (old_time, old_time))

    cm = CacheManager(envs_dir=tmp_path / "envs")
    cm.touch(prefix)

    assert history.stat().st_mtime > old_time


def test_touch_skips_recent(tmp_path: Path):
    prefix = tmp_path / "envs" / "ruff--abcd1234"
    (prefix / "conda-meta").mkdir(parents=True)
    history = prefix / "conda-meta" / "history"
    history.write_text("initial\n")

    mtime_before = history.stat().st_mtime
    cm = CacheManager(envs_dir=tmp_path / "envs")
    cm.touch(prefix)

    assert history.stat().st_mtime == mtime_before


def test_cache_key_too_long(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    long_key = "a" * 201
    with pytest.raises(ValueError, match="cache key too long"):
        cm.prefix_for(long_key)


def test_cache_key_deterministic(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    key1 = cm.cache_key("ruff", ["ruff"], ["conda-forge"])
    key2 = cm.cache_key("ruff", ["ruff"], ["conda-forge"])
    assert key1 == key2


def test_cache_key_starts_with_tool(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    key = cm.cache_key("ruff", ["ruff"], ["conda-forge"])
    assert key.startswith("ruff--")


def test_cache_key_has_hash(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    key = cm.cache_key("ruff", ["ruff"], ["conda-forge"])
    _, h = key.split("--", 1)
    assert len(h) == 16
    assert all(c in "0123456789abcdef" for c in h)


def test_cache_key_differs_with_different_specs(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    key1 = cm.cache_key("ruff", ["ruff"], ["conda-forge"])
    key2 = cm.cache_key("ruff", ["ruff>=0.4"], ["conda-forge"])
    assert key1 != key2


def test_cache_key_differs_with_different_channels(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    key1 = cm.cache_key("ruff", ["ruff"], ["conda-forge"])
    key2 = cm.cache_key("ruff", ["ruff"], ["defaults"])
    assert key1 != key2


def test_cache_key_ignores_spec_order(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    key1 = cm.cache_key("ruff", ["ruff", "pytest"], ["conda-forge"])
    key2 = cm.cache_key("ruff", ["pytest", "ruff"], ["conda-forge"])
    assert key1 == key2


def test_cache_key_differs_with_channel_order(tmp_path: Path):
    cm = CacheManager(envs_dir=tmp_path)
    key1 = cm.cache_key("ruff", ["ruff"], ["conda-forge", "bioconda"])
    key2 = cm.cache_key("ruff", ["ruff"], ["bioconda", "conda-forge"])
    assert key1 != key2


@pytest.mark.parametrize(
    "make_key",
    [
        lambda cm: cm.cache_key("ruff", ["ruff"], ["conda-forge"]),
        lambda cm: cm.script_lock_cache_key("lock: true\n"),
    ],
    ids=["specs", "lock"],
)
def test_cache_key_differs_with_platform(
    tmp_path: Path, make_key: Callable[[CacheManager], str]
):
    cm = CacheManager(envs_dir=tmp_path)
    key = make_key(cm)
    with context._override("_subdir", "linux-s390x"):
        assert make_key(cm) != key


@pytest.mark.parametrize(
    ("name", "match"),
    [
        ("", "cannot be empty"),
        ("a" * 129, "too long"),
        ("ruff@evil", "invalid tool name"),
        ("../escape", "invalid tool name"),
    ],
    ids=["empty", "too-long", "special-chars", "path-traversal"],
)
def test_cache_key_rejects_invalid_tool_name(tmp_path: Path, name: str, match: str):
    cm = CacheManager(envs_dir=tmp_path)
    with pytest.raises(ValueError, match=match):
        cm.cache_key(name, [name], ["conda-forge"])


@pytest.fixture
def use_solver(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[Path]]:
    """Factory that installs a fake solver and returns the prefixes it was given."""

    def install_solver(
        on_solve: Callable[[], None] = lambda: None,
        on_execute: Callable[[], None] = lambda: None,
    ) -> list[Path]:
        prefixes: list[Path] = []

        class FakeTransaction:
            def download_and_extract(self):
                pass

            def execute(self):
                on_execute()

        class FakeSolver:
            def __init__(self, prefix, *args, **kwargs):
                prefixes.append(Path(prefix))

            def solve_for_transaction(self):
                on_solve()
                return FakeTransaction()

        monkeypatch.setattr(
            "conda.base.context.context.plugin_manager.get_cached_solver_backend",
            lambda name=None: FakeSolver,
        )
        return prefixes

    return install_solver


def test_get_or_create_no_solver_backend(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(
        "conda.base.context.context.plugin_manager.get_cached_solver_backend",
        lambda name=None: None,
    )
    cm = CacheManager(envs_dir=tmp_path)
    with pytest.raises(SolverNotAvailableError):
        cm.get_or_create("ruff--abcd1234", ["ruff"], ["conda-forge"])
    assert list(tmp_path.iterdir()) == []


def test_get_or_create_solve_failure_cleans_up(
    tmp_path: Path, use_solver: Callable[..., list[Path]]
):
    def fail():
        raise PackagesNotFoundError(["ruff"])

    use_solver(on_solve=fail)
    cm = CacheManager(envs_dir=tmp_path)
    with pytest.raises(SolveError, match="ruff"):
        cm.get_or_create("ruff--abcd1234", ["ruff"], ["conda-forge"])
    assert list(tmp_path.iterdir()) == []


def test_get_or_create_invalid_match_spec_cleans_up(
    tmp_path: Path, use_solver: Callable[..., list[Path]]
):
    use_solver()
    cm = CacheManager(envs_dir=tmp_path)
    with pytest.raises(SolveError, match="ruff"):
        cm.get_or_create("ruff--abcd1234", ["../ruff"], ["conda-forge"])
    assert list(tmp_path.iterdir()) == []


def test_get_or_create_installs_into_final_prefix(
    tmp_path: Path, use_solver: Callable[..., list[Path]]
):
    registers: list[bool] = []
    installed = use_solver(on_execute=lambda: registers.append(context.register_envs))
    cm = CacheManager(envs_dir=tmp_path)
    prefix, created = cm.get_or_create("ruff--abcd1234", ["ruff"], ["conda-forge"])
    assert created is True
    assert prefix.is_dir()
    assert installed == [prefix]
    assert registers == [False]


def test_get_or_create_ignores_unfinished_install(
    tmp_path: Path, use_solver: Callable[..., list[Path]]
):
    unfinished = tmp_path / "ruff--abcd1234"
    (unfinished / "conda-meta").mkdir(parents=True)

    use_solver()
    cm = CacheManager(envs_dir=tmp_path)
    prefix, created = cm.get_or_create("ruff--abcd1234", ["ruff"], ["conda-forge"])
    assert created is True
    assert prefix != unfinished


def test_get_or_create_keeps_one_of_two_parallel_installs(
    tmp_path: Path, use_solver: Callable[..., list[Path]]
):
    cm = CacheManager(envs_dir=tmp_path)
    request = ("ruff--abcd1234", ["ruff"], ["conda-forge"])
    others: list[Path] = []

    def finish_other_install():
        use_solver()
        others.append(cm.get_or_create(*request)[0])

    use_solver(on_execute=finish_other_install)
    assert cm.get_or_create(*request) == (others[0], False)
    assert list(tmp_path.iterdir()) == others


def test_refresh_replaces_installed_environment(
    tmp_path: Path, use_solver: Callable[..., list[Path]]
):
    unfinished = tmp_path / "ruff--abcd123400000000"
    unfinished.mkdir()
    use_solver()
    cm = CacheManager(envs_dir=tmp_path)
    request = ("ruff--abcd1234", ["ruff"], ["conda-forge"])
    old, _ = cm.get_or_create(*request)

    new, created = cm.get_or_create(*request, refresh=True)
    assert created is True
    assert new != old
    assert set(tmp_path.iterdir()) == {unfinished, new}


@pytest.mark.parametrize("stage", ["on_solve", "on_execute"])
def test_failed_refresh_keeps_installed_environment(
    tmp_path: Path, use_solver: Callable[..., list[Path]], stage: str
):
    def fail():
        raise PackagesNotFoundError(["ruff"])

    use_solver()
    cm = CacheManager(envs_dir=tmp_path)
    request = ("ruff--abcd1234", ["ruff"], ["conda-forge"])
    old, _ = cm.get_or_create(*request)

    use_solver(**{stage: fail})
    with pytest.raises(SolveError):
        cm.get_or_create(*request, refresh=True)
    assert list(tmp_path.iterdir()) == [old]
    assert cm.get_or_create(*request) == (old, False)


def test_remove_deletes_prefix(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    prefix = tmp_path / "ruff--abcd1234"
    (prefix / "conda-meta").mkdir(parents=True)
    (prefix / "conda-meta" / "history").write_text("init\n")

    monkeypatch.setattr("conda.core.envs_manager.unregister_env", lambda path: None)
    monkeypatch.setattr("conda.core.prefix_data.PrefixData._cache_", {})

    cm = CacheManager(envs_dir=tmp_path)
    cm.remove("ruff--abcd1234")

    assert not prefix.exists()


def test_list_cached_with_entries(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    for name in ["ruff--aaa11111", "samtools--bbb22222", ".tmp-stale"]:
        entry = tmp_path / name
        entry.mkdir()
        if not name.startswith(".tmp-"):
            meta = entry / "conda-meta"
            meta.mkdir()
            (meta / "history").write_text("init\n")

    (tmp_path / "no-separator").mkdir()

    class FakePrefixData:
        def __init__(self, path):
            self.path = path

        def is_environment(self):
            return (self.path / "conda-meta" / "history").is_file()

        @property
        def created(self):
            return None

        @property
        def last_modified(self):
            return None

        def size(self):
            return 0

        def iter_records(self):
            return []

    monkeypatch.setattr("conda.core.prefix_data.PrefixData", FakePrefixData)

    cm = CacheManager(envs_dir=tmp_path)
    entries = cm.list_cached()

    tools = [entry.tool for entry in entries]
    assert "ruff" in tools
    assert "samtools" in tools
    assert len(entries) == 2


def test_cleanup_candidates_filters_by_age_and_tool(
    tmp_path: Path,
    cache_entry: Callable[..., CacheEntry],
):
    entries = [
        cache_entry(tool="ruff", key="ruff--fresh", age_days=2),
        cache_entry(tool="ruff", key="ruff--stale", age_days=40),
        cache_entry(tool="samtools", key="samtools--stale", age_days=40),
    ]

    selected = CacheManager(envs_dir=tmp_path).cleanup_candidates(
        entries,
        older_than_days=30,
        tool="ruff",
    )

    assert [entry.key for entry in selected] == ["ruff--stale"]


def test_cleanup_candidates_can_remove_all_for_tool(
    tmp_path: Path,
    cache_entry: Callable[..., CacheEntry],
):
    entries = [
        cache_entry(tool="ruff", key="ruff--fresh", age_days=2),
        cache_entry(tool="samtools", key="samtools--fresh", age_days=2),
    ]

    selected = CacheManager(envs_dir=tmp_path).cleanup_candidates(
        entries,
        older_than_days=30,
        remove_all=True,
        tool="ruff",
    )

    assert [entry.key for entry in selected] == ["ruff--fresh"]


def test_remove_entries_returns_summary(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cache_entry: Callable[..., CacheEntry],
):
    entries = [
        cache_entry(key="ruff--abcd1234", size=10),
        cache_entry(key="ruff--beef9876", size=15),
    ]
    removed: list[str] = []
    monkeypatch.setattr(
        "conda_exec.cache.CacheManager.remove",
        lambda self, key: removed.append(key),
    )

    result = CacheManager(envs_dir=tmp_path).remove_entries(entries)

    assert removed == ["ruff--abcd1234", "ruff--beef9876"]
    assert result.removed_count == 2
    assert result.total_size == 25
    assert result.removed_keys == removed
