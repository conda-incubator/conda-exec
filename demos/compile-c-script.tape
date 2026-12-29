Source demos/_settings.tape

Output demos/compile-c-script.gif
Output demos/compile-c-script.mp4

Hide
Type `eval "$(pixi shell-hook -s bash -e dev)"`
Enter
Wait /\)/
Type `export PS1="$DEMO_PS1" && export SHELL=/bin/bash && export CONDARC="$(pwd)/demos/condarc" && export FIXTURES="$(pwd)/demos/fixtures" && export CONDA_EXEC_HOME=/tmp/conda-exec-demo-compile-c-script && rm -rf "$CONDA_EXEC_HOME" /tmp/conda-exec-demo-compile-c-script-work && mkdir -p /tmp/conda-exec-demo-compile-c-script-work && cd /tmp/conda-exec-demo-compile-c-script-work && export HOME="$PWD"`
Enter
Wait /\$/
Type `cp "$FIXTURES/primes.c" .`
Enter
Wait /\$/
Type "clear"
Enter
Wait /\$/
Sleep 500ms
Show

Type "# A C file that says how to compile and run it"
Enter
Sleep 500ms

Type@80ms `bat primes.c`
Enter
Wait /\$/
Sleep 5s

Type@80ms `clear`
Enter
Wait /\$/
Sleep 200ms

Type "# conda-exec installs gcc, compiles the file and runs the program"
Enter
Sleep 500ms

Type@80ms `conda exec --script primes.c`
Enter
Wait /\$/
Sleep 3s

Type "# Arguments go to the program"
Enter
Sleep 500ms

Type@80ms `conda exec --script primes.c 100`
Enter
Wait /\$/
Sleep 3s
