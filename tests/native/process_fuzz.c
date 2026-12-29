/* The names and texts src/jobs/process.c takes before it clears or starts anything. */
#define _GNU_SOURCE
#include "../../src/jobs/process.c"
#include "feed.h"
#include <sys/stat.h>

int LLVMFuzzerInitialize(int *count, char ***words) {
    (void)count; (void)words;
    own_folder();
    CHECK(!mkdir("jobs", 0700) && !mkdir("compute-jobs", 0700));
    return 0;
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    static unsigned turn;
    struct feed f = {data, size};
    uint8_t which = next_byte(&f);
    size_t an, bn;
    char *a = part(&f, &an), *b = part(&f, &bn);
    char keep[] = "jobs/keep";
    CHECK(!mkdir(keep, 0700) || errno == EEXIST);
    if (which % 2) {
        dev_job_clear(a, an, which & 2);
    } else if (++turn % 32 == 0) {
        /* There is no such job folder, so the child ends before it runs anything. */
        int32_t pid = which & 2 ? dev_rewrite_start(7 + which / 4 % 4, a, an, b, bn) : dev_job_start(a, an, which / 4 % 20, 0);
        if (pid > 1) dev_job_poll(pid, 1);
    } else {
        dev_rewrite_start(which, a, an, "", 0);
        dev_job_start(a, an, 0, 0);
    }
    CHECK(!access(keep, F_OK));
    free(a); free(b);
    return 0;
}
