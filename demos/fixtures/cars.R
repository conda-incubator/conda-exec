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
