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
