# Scripts in any language

conda-exec reads two kinds of blocks in scripts. Python scripts use
[PEP 723](https://peps.python.org/pep-0723/) metadata, and scripts in other
languages use a `conda-script` block. This page explains why there are two, and
the choices behind the second one.

## Why PEP 723 isn't enough

PEP 723 was written for Python. Its `dependencies` are PyPI packages, its
version field is `requires-python`, and a tool that reads it already knows that
Python will run the file.

An R or C file needs two more facts: which comment characters surround the
block, and which command runs the file. For a C program that command also has to
compile it. The `conda-script` format covers both. The comment prefix can be
anything without letters or digits, and the `entrypoint` is part of the block.

A Python script can use either block. PEP 723 is the better choice for Python,
because uv, pipx and other tools read it as well, and because conda-exec can
[lock](script-locks.md) such scripts.

## Why it needs `--script`

The format comes from the developers of pixi, who published it as a
[draft](https://github.com/prefix-dev/pixi/issues/3751). There is no conda
standard for it yet, and details can change. Asking for `--script` means that
nobody depends on the draft without noticing. pixi has the same option in
`pixi run --script`, so a script with this block isn't tied to conda-exec.

The option also settles what the argument means. `conda exec ruff` runs the
package `ruff`, even if there is a file with that name in the current directory.
With `--script`, the argument is always a file.

## Why the entrypoint isn't a shell command

A shell would have been less work, but there isn't one that exists everywhere.
`sh` and `cmd.exe` disagree about quotes and variables, so an entrypoint written
on Linux would often fail on Windows. Paths with spaces are another common
source of bugs in shell commands.

conda-exec splits the entrypoint into arguments itself. The values of
`${SCRIPT}` and `${CACHE}` are never split, so a path with spaces stays a single
argument, and nothing in a path can add another command.

The price is that pipes and redirects don't work. Scripts that need them can
start a shell in the entrypoint, and are then limited to platforms with that
shell.

## Why unsupported keys are errors

conda's solvers don't know every key of the draft, and they ignore the ones they
don't know. A dependency with `when = "__win"` would then be installed on Linux
too, and you would only find out when something breaks. conda-exec reports such
keys before it installs anything.

## Why these environments are activated

For tools and Python scripts, conda-exec only adds the environment to `PATH`.
[Most programs](security.md) need nothing else.
Compilers do: their packages contain `activate.d` scripts that set variables
such as `CC` and `CFLAGS`. A block can name any program, so conda-exec always
activates the environment, as the draft requires.

## Why `${CACHE}` is part of the environment

A compiled program often depends on libraries from its environment. If the
packages change, the old program may not work anymore. Because `${CACHE}` is in
the environment, a changed block starts with an empty folder, and cleaning up
the environment leaves nothing behind.

Scripts with the same block share an environment, so each script has its own
folder in it. The folder is chosen by the path of the script. After moving a
script, its first run starts with an empty folder.
