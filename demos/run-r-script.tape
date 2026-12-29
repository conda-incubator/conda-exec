Source demos/_settings.tape

Output demos/run-r-script.gif
Output demos/run-r-script.mp4

Hide
Type `eval "$(pixi shell-hook -s bash -e dev)"`
Enter
Wait /\)/
Type `export PS1="$DEMO_PS1" && export SHELL=/bin/bash && export CONDARC="$(pwd)/demos/condarc" && export FIXTURES="$(pwd)/demos/fixtures" && export CONDA_EXEC_HOME=/tmp/conda-exec-demo-run-r-script && rm -rf "$CONDA_EXEC_HOME" /tmp/conda-exec-demo-run-r-script-work && mkdir -p /tmp/conda-exec-demo-run-r-script-work && cd /tmp/conda-exec-demo-run-r-script-work && export HOME="$PWD"`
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

Type "# This R script lists its packages in a comment"
Enter
Sleep 500ms

Type@80ms `bat cars.R`
Enter
Wait /\$/
Sleep 5s

Type@80ms `clear`
Enter
Wait /\$/
Sleep 200ms

Type "# conda-exec installs R and the package, then runs the script"
Enter
Sleep 500ms

Type@80ms `conda exec --script cars.R`
Enter
Wait /\$/
Sleep 4s

Type "# The next run starts right away"
Enter
Sleep 500ms

Type@80ms `conda exec --script cars.R 1`
Enter
Wait /\$/
Sleep 3s
