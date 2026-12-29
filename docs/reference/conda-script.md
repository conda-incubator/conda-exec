# conda-script blocks

A `conda-script` block lists the packages of a script in any language and the
command that runs it. conda-exec implements a
[draft](https://github.com/prefix-dev/pixi/issues/3751) of the format, and only
runs these scripts with [`--script`](cli.md).

```r
# /// conda-script
# channels = ["conda-forge"]
# entrypoint = "Rscript ${SCRIPT}"
#
# [dependencies]
# r-base = ">=4.4"
# r-jsonlite = "*"
# /// end-conda-script
```

## Block syntax

- The block starts with a line that ends in `/// conda-script`. The text before
  it is the comment prefix, such as `# `, `// ` or `-- `. The prefix can't
  contain letters or digits.
- Every line up to the end marker `/// end-conda-script` starts with the same
  prefix. Empty lines can leave out the space at its end.
- The content is [TOML 1.1](https://toml.io/en/v1.1.0), so inline tables can
  span several lines.
- A file can have one `conda-script` block. It can't have a
  [`# /// script` block](script-metadata.md) as well.
- conda-exec doesn't look for a block in files larger than 10 MB.

## Keys

`channels`
: Required. A list of the channels to search, in this order. Channels from
  `--channel` come after them. If both are empty, conda-exec uses the channels
  from your conda configuration.

`entrypoint`
: Required. The command that runs the script, as a string or as a
  [table with platforms](#entrypoint-platforms).

`dependencies`
: A table of package names. The value is a version such as `"*"` or `">=4.4"`,
  or a [table](#dependency-keys). Packages from `--with` are added to them.

`tool`
: Settings for other tools. conda-exec ignores this table.

Other keys are errors.

(dependency-keys)=

### Dependency keys

| Key | Value | Example |
|---|---|---|
| `version` | Version constraint | `">=2.4,<3"` |
| `build` | Build string, `*` matches anything | `"*cuda*"` |
| `channel` | Channel of this package | `"bioconda"` |
| `url` | Address of a package file | `"https://example.com/six-1.17.0-0.conda"` |
| `md5`, `sha256` | Checksum of the package file | |
| `when` | Condition for installing the package | `"__win"` |
| `extras` | List of optional dependency groups | `["test"]` |
| `flags` | List of build variants | `["blas:*"]` |

`when`, `extras` and `flags` need the rattler solver, which is conda's default.
With another solver they are errors.

(entrypoint-platforms)=

### Entrypoint platforms

The keys of an `entrypoint` table are platforms. conda-exec uses the first of
these keys that exists:

1. The platform, such as `linux-64` or `osx-arm64`
2. The operating system: `linux`, `osx` or `win`
3. `unix`, for every platform except Windows

## Entrypoint syntax

conda-exec runs the entrypoint itself, without a shell. An entrypoint can use:

| Syntax | Meaning |
|---|---|
| `'...'` | Text without any replacements |
| `"..."` | Text with variables and `$(...)`, always a single argument |
| `${NAME}` | Value of a variable |
| `$(command)` | Output of a command, split at spaces unless it is in double quotes |
| `a && b` | Run `b` if `a` succeeds |

Other shell syntax is an error. That includes pipes, redirects, `;`, `&` and
`$NAME` without braces. A backslash has no special meaning.

There are two variables:

`${SCRIPT}`
: Absolute path of the script.

`${CACHE}`
: A folder for files that should be kept between runs. Every script has its own,
  and it is removed together with the environment.

## How the entrypoint runs

- Command-line arguments are added to the last command.
- The commands run in the current directory.
- The environment is activated, including the `activate.d` scripts of its
  packages.
- Programs are looked up on `PATH`, which starts with the environment. A program
  in the current directory needs a path such as `./build`.
- The exit code is the one of the last command that ran. If a command in
  `$(...)` fails, conda-exec stops with exit code 1.

## Differences from the draft

- `build-number` and `subdir` are errors, because conda's solvers ignore them.
- `--lock` doesn't support these scripts.

## Cache key

The environment is named `script--{hash}`. The hash includes the packages, the
channels and the platform, so scripts with the same block share an environment.
See [Cache layout](cache-layout.md) for the location.
