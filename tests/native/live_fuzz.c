/* What src/services/live.c reads from pages, profiles, commands and children. */
#include "../../src/services/live.c"
#include "feed.h"

void dev_files_back(void) {}
int dev_own_group(pid_t pid) { return !setpgid(pid, pid) || getpgid(pid) == (pid ? pid : getpid()); }

int LLVMFuzzerInitialize(int *count, char ***words) {
    (void)count; (void)words;
    own_folder();
    return !dev_live_prepare();
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    struct feed f = {data, size};
    uint8_t which = next_byte(&f);
    size_t an, bn, cn;
    char *a = part(&f, &an), *b = part(&f, &bn), *c = part(&f, &cn);
    switch (which % 6) {
    case 0: {
        int far = dev_live_address(a, an, 0), self = dev_live_address(a, an, 1);
        CHECK((far < 0) == (self < 0));
        CHECK(!(far > 0 && self > 0));
        break;
    }
    case 1: {
        /* The deny list is one address a line. An entry nobody can read refuses all. */
        char name[INET6_ADDRSTRLEN + 1], *list = malloc(bn + sizeof name + 1);
        struct address to;
        if (terminated(a, an, name, sizeof name) && parsed(name, &to)) {
            memcpy(list, b, bn);
            snprintf(list + bn, sizeof name + 1, "\n%s", name);
            CHECK(memchr(b, 0, bn) || denied(&to, list));
        }
        free(list);
        break;
    }
    case 2: {
        char *block = NULL, **list = split(a, an, &block);
        if (list) {
            size_t total = 0;
            for (char **at = list; *at; ++at) total += strlen(*at) + 1;
            CHECK(total == an);
        }
        free(list);
        free(block);
        break;
    }
    case 3: {
        /* A child's stderr. Only the newest bytes are kept, in order. */
        int ends[2];
        uint8_t out[TAIL];
        CHECK(!pipe(ends) && nonblocking(ends[0]));
        struct live *h = track(CHILD);
        h->tail = malloc(TAIL);
        h->err = ends[0];
        size_t sent = 0;
        for (int i = 0; i < 1 + which / 6 % 16 && an && an <= 4096; ++i) {
            CHECK(write(ends[1], a, an) == (ssize_t)an);
            sent += an;
            drain(h);
        }
        size_t cap = bn < sizeof out ? bn : sizeof out;
        int64_t n = dev_live_tail(h, out, cap);
        CHECK(n >= 0 && (size_t)n == (sent < cap ? sent : cap));
        for (int64_t i = 0; i < n; ++i) CHECK(out[n - 1 - i] == (uint8_t)a[an - 1 - (size_t)i % an]);
        close(ends[0]);
        close(ends[1]);
        untrack(h);
        break;
    }
    case 4: {
        /* The lock a browser leaves in its profile is a link with free text. */
        uint8_t out[64];
        char target[512];
        if (terminated(a, an, target, sizeof target) && !symlink(target, "lock")) {
            int64_t n = dev_live_readlink("lock", 4, out, sizeof out);
            CHECK(an < sizeof out ? n == (int64_t)an && !memcmp(out, a, an) : n == -1);
            int same = an == bn && !memcmp(a, b, an);
            CHECK(dev_live_unlink("lock", 4, b, bn) == same);
            CHECK(same || !unlink("lock"));
        }
        break;
    }
    default: {
        struct live *h = dev_live_upstream(a, an, b, bn, c, cn, which & 64);
        if (h) dev_live_close(h);
    }
    }
    free(a); free(b); free(c);
    return 0;
}
