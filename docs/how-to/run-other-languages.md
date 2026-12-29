# Run scripts in other languages

This guide shows how to run scripts in languages such as R, C or JavaScript
with a `conda-script` block. For Python scripts, use PEP 723 metadata as
described in [Run scripts with dependencies](run-scripts.md).

```{warning}
This is experimental. The format is a
[draft](https://github.com/prefix-dev/pixi/issues/3751) that can still change.
```

## Run a script with an interpreter

Put the block in a comment at the top of the script. List the interpreter as a
dependency and use it in the entrypoint, with `${SCRIPT}` for the path of the
script:

```javascript
// /// conda-script
// channels = ["conda-forge"]
// entrypoint = "node ${SCRIPT}"
//
// [dependencies]
// nodejs = "*"
// /// end-conda-script
console.log(`Hello from Node.js ${process.version}`, process.argv.slice(2));
```

```bash
conda exec --script hello.js
```

Every line of the block starts with the same comment prefix. These are the
prefixes, packages and entrypoints for some languages:

| Language | Prefix | Package | Entrypoint |
|---|---|---|---|
| Bash | `# ` | `bash` | `bash ${SCRIPT}` |
| Batch | `:: ` | | `${SCRIPT}` |
| Go | `// ` | `go` | `go run ${SCRIPT}` |
| JavaScript | `// ` | `nodejs` | `node ${SCRIPT}` |
| Julia | `# ` | `julia` | `julia ${SCRIPT}` |
| Lua | `-- ` | `lua` | `lua ${SCRIPT}` |
| Perl | `# ` | `perl` | `perl ${SCRIPT}` |
| PowerShell | `# ` | `powershell` | `pwsh -NoProfile -File ${SCRIPT}` |
| R | `# ` | `r-base` | `Rscript ${SCRIPT}` |
| Ruby | `# ` | `ruby` | `ruby ${SCRIPT}` |
| Rust | `// ` | `rust` | `rustc ${SCRIPT} -o ${CACHE}/main && ${CACHE}/main` |

In Batch files, use `::` for the block, because the prefix can't contain
letters such as `REM`.

conda-forge has no `bash` and `julia` packages for Windows. For macOS, it only
has an Intel build of `julia`. To use it on Apple silicon, set
`CONDA_SUBDIR=osx-64`.

## Combine command-line tools in a shell script

List the tools as dependencies, and use them in the script as if they were
installed. This script prints the positions of the reads in a SAM or BAM file:

```bash
# /// conda-script
# channels = ["conda-forge", "bioconda"]
# entrypoint = "bash ${SCRIPT}"
#
# [dependencies]
# bash = "*"
# samtools = ">=1.19"
# bedtools = ">=2.31"
# /// end-conda-script
set -euo pipefail

samtools view -b "$1" | bedtools bamtobed -i -
```

```bash
conda exec --script positions.sh reads.sam
```

This works in every language. For example, a PowerShell script can use `git`,
and a Rust program can start `sqlite3`.

## Compile a script and run the result

Write the compiled program to `${CACHE}`, and run it after `&&`:

```c
// /// conda-script
// channels = ["conda-forge"]
// entrypoint = "gcc -O2 ${SCRIPT} -o ${CACHE}/primes && ${CACHE}/primes"
//
// [dependencies]
// gcc = "*"
// /// end-conda-script
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    int limit = argc > 1 ? atoi(argv[1]) : 50;
    for (int n = 2; n <= limit; n++) {
        int prime = 1;
        for (int d = 2; d * d <= n; d++)
            if (n % d == 0) prime = 0;
        if (prime) printf("%d ", n);
    }
    printf("\n");
    return 0;
}
```

```bash
conda exec --script primes.c
```

`${CACHE}` is a folder that belongs to this script and is still there on the
next run. The entrypoint runs every time, so the script is compiled every time
as well.

:::{image} ../../demos/compile-c-script.gif
:alt: Demo showing conda exec --script compiling and running a C file
:width: 100%
:::

On macOS, gcc from conda-forge prints warnings about a `duplicate -rpath`. You
can ignore them.

If the program uses a library, add the library and `pkg-config` to the
dependencies, and insert the compiler flags with `$(...)`:

```toml
entrypoint = "gcc ${SCRIPT} $(pkg-config --cflags --libs glib-2.0) -o ${CACHE}/main && ${CACHE}/main"

[dependencies]
gcc = "*"
glib = "*"
pkg-config = "*"
```

## Use npm packages

Many JavaScript libraries are only on npm. Install them into `${CACHE}` before
the script runs, and tell Node.js where to find them:

```javascript
// /// conda-script
// channels = ["conda-forge"]
// entrypoint = "npm install --silent --prefix ${CACHE} axios && env NODE_PATH=${CACHE}/node_modules node ${SCRIPT}"
//
// [dependencies]
// nodejs = "*"
// /// end-conda-script
const axios = require('axios');

axios
    .get('https://api.github.com/repos/conda-incubator/conda-exec')
    .then((response) => console.log(response.data.full_name));
```

```bash
conda exec --script repo.js
```

Later runs are faster, because npm finds the packages in `${CACHE}`. This
entrypoint needs the `env` command, so it works on Linux and macOS. `NODE_PATH`
only works with `require()`, and `import` ignores it.

## Pass arguments

Arguments after the script go to the last command of the entrypoint. In the
example above that is the compiled program, so this prints the primes up to 100:

```bash
conda exec --script primes.c 100
```

If the first argument starts with a dash, add `--` before it:

```bash
conda exec --script primes.c -- --help
```

## Support more than one platform

If the command differs between platforms, make `entrypoint` a table. To install
a package only on some platforms, add `when`:

```toml
channels = ["conda-forge"]

[entrypoint]
win = "gcc ${SCRIPT} -o ${CACHE}/root.exe && ${CACHE}/root.exe"
unix = "gcc ${SCRIPT} -o ${CACHE}/root -lm && ${CACHE}/root"

[dependencies]
gcc = "*"
zlib = { version = "*", when = "__win" }
```

`unix` covers Linux and macOS. `linux`, `osx` or a platform such as
`linux-aarch64` take precedence over it.

## Use pipes or redirects

The entrypoint isn't run by a shell, so `|` and `>` are errors in it. If you
need them, start a shell yourself:

```toml
entrypoint = "bash -c 'sort \"$1\" | uniq -c' bash ${SCRIPT}"
```

## Start the script directly

If your language ignores a first line that starts with `#!`, as Bash, R,
JavaScript and Rust do, add this one:

```text
#!/usr/bin/env -S ce --script
```

```bash
chmod +x hello.js
./hello.js
```

This works on macOS and on Linux with a current version of `env`. The name of
the file doesn't matter, so it can also be called `hello`.

## Try another package version

Add packages for a single run with `--with`. This runs the script with an older
version of Node.js, if the block allows it:

```bash
conda exec --with "nodejs=24" --script hello.js
```

## Clear the files in `${CACHE}`

`--refresh` creates the environment again, with an empty `${CACHE}` folder:

```bash
conda exec --refresh --script primes.c
```

`conda exec --clean` removes the folder together with the environment.

## See also

- [conda-script blocks](../reference/conda-script.md) for all keys and the
  entrypoint syntax
- [Scripts in any language](../explanation/conda-script.md) for the reasons
  behind the design
- [CondaScriptError](../reference/errors.md) if a script
  doesn't start
