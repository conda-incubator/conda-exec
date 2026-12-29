# Security model

conda-exec runs binaries from environments it creates from conda packages.
That is a trust decision. This page describes what conda-exec checks and
what it delegates to conda.

## Trust boundaries

```{warning}
conda-exec trusts your configured channels completely. Running
`conda exec sometool` downloads and executes binaries from those channels
without additional verification. Only use channels you trust, and be
careful when adding third-party channels via `--channel` or
`[tool.conda].channels` in script metadata.
```

conda-exec trusts the conda solver and the configured package repositories.
If a user runs `conda exec ruff`, they are trusting that the `ruff` package
from the selected channels contains what it claims. conda-exec does not add
verification beyond what conda itself provides. Channel trust, package
signatures, and repository integrity are delegated to conda.

What conda-exec controls is the path after package installation: which
binary is selected, how it is invoked, and what environment variables are
passed to it.

## Script lock trust

Script lockfiles are trusted input. Running a script from lock data can
install packages into a cached prefix, and package installation may execute
conda package hooks under the current user account.

conda-exec only auto-uses generated lock data when it carries a digest that
matches the current script dependency input. This prevents stale sidecars
from silently overriding changed script metadata. It is not a substitute for
trusting the lockfile itself: anyone who can modify a sidecar lockfile in a
shared directory can also construct matching generated metadata.

Use `--ignore-lock` to bypass discovered lock data for a run, and only use
sidecar or embedded lock data from repositories and directories you trust.

## Binary discovery and symlink safety

When you run `conda exec ruff`, conda-exec looks for a binary named `ruff`
in the cached environment's `bin/` directory. On Windows, it looks in the
directories that conda adds to PATH, such as `Scripts/` and `Library/bin/`.
The critical question is whether that binary resolves inside the
environment.

A malicious or misconfigured package could install a symlink that points
outside the prefix. For example, `prefix/bin/ruff` could point to a program
under `/usr/bin`. conda-exec validates the resolved path before running it.

The `find_binary()` function prevents this. After locating a candidate binary, it resolves the full path through any symlinks and checks that the resolved path is still within the environment prefix using `is_within_prefix()`:

```python
def is_within_prefix(path: Path, resolved_prefix: Path) -> bool:
    try:
        return path.resolve().is_relative_to(resolved_prefix)
    except (OSError, ValueError):
        return False
```

If the resolved binary escapes the prefix, `find_binary()` returns `None` and the tool invocation fails with a "command not found" error rather than executing an unexpected binary. Errors during resolution (broken symlinks, permission issues) are also treated as failures, defaulting to the safe outcome.

The prefix is resolved before comparison, so the check is between resolved
paths rather than textual path fragments.

## Subprocess execution

conda-exec invokes tools using `subprocess.run` with a list of arguments:

```python
subprocess.run([str(binary), *args], env=env)
```

On Unix and for native Windows executables (`.exe`), this is not a shell invocation. The binary path and all arguments are passed directly to the operating system's process creation APIs, bypassing shell interpretation.

On Windows, `.bat` and `.cmd` launchers are batch scripts. Python may route those through `cmd.exe` even when `shell=False`, so their argument handling follows Windows batch-file rules. conda-exec prefers `.exe` over `.bat` and `.cmd` when multiple launchers exist, but users should treat batch-backed tools as having a weaker shell-injection boundary than native executables.

The only modification to the subprocess environment is PATH manipulation. In the default mode, the prefix's `bin/` directory (on Windows, directories such as `Scripts/` and `Library/bin/`) is prepended to PATH so the tool can find its own dependencies. With `--activate`, conda's activator is used to build environment variables such as `CONDA_PREFIX`.

## Scripts in other languages

The `entrypoint` of a [conda-script block](../reference/conda-script.md) can name any command, so running such a script requires the same trust as running any other program. The block is only used with `--script`.

conda-exec parses the entrypoint and starts its commands without a shell. The path of the script is always a single argument, and syntax such as `;`, `|` and backticks is an error. Programs are looked up on `PATH`. Windows would also search the current directory first, which conda-exec avoids, so that a `gcc.exe` next to a script isn't used by accident.

These environments are fully activated, which runs the `activate.d` scripts of the installed packages. This is code from the same packages that the script uses, so it adds no new source of code to trust.

## Scripts from URLs

A script from a URL can do everything that a local script can, and its author can change it between two runs. conda-exec doesn't check where it comes from or whether it changed, so it needs the same trust as any program you download and start.

Only `https` is accepted, also after a redirect, so that nobody can change the script on its way to you. Downloads stop at 10 MB. The file is in a temporary directory that only your user can access, and is deleted when the script ends.

## Cache key validation

Cache keys control which directory on disk an environment maps to. If a cache key could be manipulated to contain path traversal sequences, an attacker could potentially read from or write to arbitrary filesystem locations.

Three layers of validation prevent this:

1. `SAFE_TOOL_RE` only allows `[a-zA-Z0-9_][a-zA-Z0-9_.+-]*`. This rules out `/`, `..`, null bytes, and other characters that have special meaning in file paths.

2. `SAFE_KEY_RE` validates the complete `{tool}--{hash}` format, ensuring the hash portion contains only hex digits.

3. Even if a key somehow passes both regexes, `prefix_for()` resolves the constructed path and verifies it is within the envs directory using `is_relative_to()`. This is the final safety net. On case-insensitive filesystems, Unicode normalization edge cases, or any other situation where regex validation might be insufficient, the resolved path check catches the escape.

Keys are also length-limited to 200 characters to prevent filesystem issues and potential buffer-related problems on platforms with strict path length limits.

## File size limits

When parsing PEP 723 inline metadata from script files, conda-exec checks the file size before reading. Files larger than 10 MB are skipped entirely, and `parse_script_metadata()` returns `None`.

This prevents memory exhaustion if conda-exec is pointed at a large binary file or a generated data file that happens to have a `.py` extension. Without this limit, reading a multi-gigabyte file into memory to search for a metadata block would be a denial-of-service risk, particularly in automated pipelines.

## Atomic file operations

Every environment is installed into its own new directory, and conda-exec creates a `.conda-exec-complete` file in it when the install has finished. Tools only run from directories that contain this file.

If the download or extraction fails midway, the directory is removed. If the process is killed, the unfinished directory has no `.conda-exec-complete` file and is never used.

Two processes that create the same environment simultaneously write to different directories, so they can't corrupt each other. This works without file locking, which is notoriously unreliable across platforms and filesystems.

## No shell activation by default

When conda-exec runs a tool, it does *not* compute activation environment variables by default. It only prepends the environment's `bin/` directory to PATH:

```python
env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
```

Activation mode, triggered by the `--activate` flag, uses conda's activation logic to compute environment variables like `CONDA_PREFIX` and `CONDA_DEFAULT_ENV`. conda-exec does not invoke a shell activation script for the parent process.

If a package requires `activate.d/` shell scripts, use a named conda environment with `conda run` or an explicitly activated shell instead. conda-exec's activation mode is intended for tools that need activation environment variables, not tools that depend on shell-script side effects. The only exception is [scripts in other languages](conda-script.md), which always run in a fully activated environment.

The default PATH-only mode keeps the subprocess environment small. Most CLI tools (linters, formatters, compilers) do not need activation and work correctly with just PATH. By making activation opt-in, conda-exec reduces the amount of environment rewriting done by default. Users who need activation variables (for tools that depend on `CONDA_PREFIX` or package-specific environment variables) can explicitly request them.

## Environment isolation

Each unique combination of specs, channels and platform produces a separate cached environment. Environments are never shared between different spec combinations, even if one is a subset of another. `conda exec ruff` and `conda exec ruff --with black` create two independent environments.

This prevents interference between tool invocations. A tool cannot be affected by packages that were installed for a different invocation, and removing one cached environment has no effect on others.

The isolation also means that cached environments are self-contained conda prefixes. They have their own `conda-meta/`, their own package records, and their own binary directories. There is no shared state between environments beyond the filesystem directory that contains them.

## Summary of guarantees

| Threat | Mitigation |
|--------|-----------|
| Symlink escape from prefix | `is_within_prefix()` resolves and validates binary paths |
| Shell injection via tool name or args | `subprocess.run` with list arguments; native executables bypass shell parsing |
| Stale script lock data | Generated input digest must match current script dependency input |
| Path traversal via cache key | Regex validation + resolved path `is_relative_to()` check |
| Partial environment on crash | Only environments with a completion marker are used |
| Memory exhaustion from large scripts | 10 MB file size limit on script parsing |
| Activation environment side effects | PATH-only mode by default, activator env vars opt-in via `--activate` |
| Cross-environment interference | Fully isolated prefixes per spec combination |
| Concurrent environment creation | Separate directory for every install |
