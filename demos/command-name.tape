Source demos/_settings.tape

Output demos/command-name.gif
Output demos/command-name.mp4

Hide
Type `eval "$(pixi shell-hook -s bash -e dev)"`
Enter
Wait /\)/
Type `export PS1="$DEMO_PS1" && export SHELL=/bin/bash && export CONDARC="$(pwd)/demos/condarc" && export FIXTURES="$(pwd)/demos/fixtures" && export CONDA_EXEC_HOME=/tmp/conda-exec-demo-command-name && rm -rf "$CONDA_EXEC_HOME" /tmp/conda-exec-demo-command-name-work && mkdir -p /tmp/conda-exec-demo-command-name-work && cd /tmp/conda-exec-demo-command-name-work && export HOME="$PWD"`
Enter
Wait /\$/
Type `cp "$FIXTURES/cars.R" .`
Enter
Wait /\$/
Type "clear"
Enter
Wait /\$/
Sleep 500ms
Show

Type "# The command is called rg, but its package is ripgrep"
Enter
Sleep 500ms

Type@80ms `conda exec --spec ripgrep rg toJSON cars.R`
Enter
Wait /\$/
Sleep 3s

Type "# Packages can also have several commands, like npx from nodejs"
Enter
Sleep 500ms

Type@80ms `conda exec --spec nodejs npx --version`
Enter
Wait /\$/
Sleep 3s
