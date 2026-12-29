# Run an R script with its packages

In this tutorial you will run an R script without installing R first. The
script lists the packages it needs, and conda-exec installs them for it.

## Prerequisites

- conda 26.10 or later
- conda-exec installed (`conda install -c conda-forge conda-exec`)

```{note}
The `conda-script` format in this tutorial is experimental and can still
change.
```

## Step 1: Write the script

Create a file called `cars.R`:

```r
# /// conda-script
# channels = ["conda-forge"]
# entrypoint = "Rscript ${SCRIPT}"
#
# [dependencies]
# r-base = "*"
# /// end-conda-script

print(head(mtcars, 3))
```

The first lines are a comment, so R ignores them. conda-exec reads them and
learns that the script needs R, and that `Rscript` runs it. The last line
prints three rows of a table that comes with R.

## Step 2: Run it

```bash
conda exec --script cars.R
```

The first run downloads R, so it can take a minute. After conda's progress
output you will see the table:

```text
Creating environment for script... done (5.9s)
               mpg cyl disp  hp drat    wt  qsec vs am gear carb
Mazda RX4     21.0   6  160 110 3.90 2.620 16.46  0  1    4    4
Mazda RX4 Wag 21.0   6  160 110 3.90 2.875 17.02  0  1    4    4
Datsun 710    22.8   4  108  93 3.85 2.320 18.61  1  1    4    1
```

Run the same command again. Now the table appears right away, because the
environment already exists.

## Step 3: Add a package

Next, print the fastest cars as JSON. This needs the `jsonlite` package, which
is called `r-jsonlite` on conda-forge. Replace the contents of `cars.R` with:

```r
# /// conda-script
# channels = ["conda-forge"]
# entrypoint = "Rscript ${SCRIPT}"
#
# [dependencies]
# r-base = "*"
# r-jsonlite = "*"
# /// end-conda-script

library(jsonlite)

args <- commandArgs(trailingOnly = TRUE)
count <- if (length(args) > 0) as.integer(args[1]) else 3

fastest <- mtcars[order(mtcars$qsec), c("hp", "qsec")]
print(toJSON(head(fastest, count), pretty = TRUE))
```

Run it:

```bash
conda exec --script cars.R
```

Notice that conda-exec creates an environment again. The list of packages has
changed, so the script gets a new one that includes `jsonlite`.

## Step 4: Pass an argument

The script takes the number of cars as an argument. Add it after the file name:

```bash
conda exec --script cars.R 1
```

```text
[
  {
    "hp": 264,
    "qsec": 14.5,
    "_row": "Ford Pantera L"
  }
]
```

This time there was nothing to install. Only the argument is new, and the
packages are the same.

:::{image} ../../demos/run-r-script.gif
:alt: Demo showing conda exec --script running an R script with a conda-script block
:width: 100%
:::

## Next steps

You now have an R script that anyone with conda-exec can run with the same
command, even if they don't have R.

- To compile a script, or to start it without typing `conda exec`, see
  [Run scripts in other languages](../how-to/run-other-languages.md).
- All keys of the block are listed in
  [conda-script blocks](../reference/conda-script.md).
- For Python scripts, continue with
  [Run a script with inline dependencies](run-script.md).
