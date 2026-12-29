/* What src/host.c reads from the hub, from files a person or a turn can edit, and from settings. */
#define _GNU_SOURCE
#include "../../src/host.c"
#include "feed.h"

int LLVMFuzzerInitialize(int *count, char ***words) {
    (void)count; (void)words;
    own_folder();
    curl_global_init(CURL_GLOBAL_DEFAULT);
    return 0;
}

static void put(const char *name, const char *data, size_t n) {
    FILE *file = fopen(name, "w");
    CHECK(file && fwrite(data, 1, n, file) == n && !fclose(file) && !chmod(name, 0600));
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    struct feed f = {data, size};
    uint8_t which = next_byte(&f);
    size_t an, bn, cn;
    char *a = part(&f, &an), *b = part(&f, &bn), *c = part(&f, &cn);
    memset(&live, 0, sizeof live);
    switch (which % 9) {
    case 0:
        link_patch_path(a, an);
        browser_file(a, an);
        dev_allocated(a, an);
        break;
    case 1: {
        /* One request as the real mode sends it: origin, path and key. */
        put("token", c, cn);
        const char *token = which & 16 ? "tico-file:token" : "synthetic";
        if (dev_live(a, an, token, strlen(token), "", 0)) {
            struct transfer *t = prepare(0, b, bn, c, cn, which & 32 ? "key" : "", which & 32 ? 3 : 0, 64);
            if (t) {
                CHECK(t->headers);
                for (struct curl_slist *h = t->headers; h; h = h->next) CHECK(!strpbrk(h->data, "\r\n"));
                dev_drop(t);
            }
            uint8_t host[64];
            dev_live_host(host, sizeof host);
        }
        break;
    }
    case 2: {
        /* The bearer in a file: trimmed, printable and whole, or none. */
        size_t cap = 2 + bn % 5000;
        char *out = malloc(cap);
        put("token", a, an);
        strcpy(live.token, "tico-file:token");
        if (live_token(out, cap)) {
            size_t n = strlen(out);
            CHECK(n && n < cap && out[0] > 32 && out[n - 1] > 32 && memmem(a, an, out, n));
        }
        free(out);
        break;
    }
    case 3: {
        put("ca", a, an);
        dev_ca_usable("ca", 2);
        dev_ca_usable(b, bn);
        break;
    }
    case 4: {
        /* The number of a turn, from a lease file. */
        put("lease", a, an);
        live.active = which & 16;
        int fd = open("lease", O_RDONLY | O_CLOEXEC);
        CHECK(fd >= 3 && !unlink("lease"));
        CHECK(dev_tool_turn((uint64_t)fd) >= 0);
        close(fd);
        break;
    }
    case 5: {
        /* A reply that arrives in pieces must be kept whole up to its limit, in little more room than it needs. */
        size_t room = bn * 4;
        struct sink s = {.cap = room};
        for (size_t at = 0; at < an;) {
            size_t some = 1 + (uint8_t)a[at] % 97;
            if (some > an - at) some = an - at;
            size_t took = receive(a + at, which & 16 ? 1 : some, which & 16 ? some : 1, &s);
            CHECK(took == some || (!took && at + some > room));
            if (!took) break;
            at += some;
        }
        CHECK(s.n <= room && s.room <= room && (s.room <= 4096 || s.room < 2 * s.n) && (!s.n || !memcmp(s.p, a, s.n)));
        free(s.p);
        break;
    }
    case 6: {
        uint8_t out[128];
        dev_within(a, an, b, bn);
        dev_real_path(a, an, out, sizeof out);
        dev_host_env(a, an, out, sizeof out);
        int dir = checkout_dir(a, an);
        if (dir >= 0) close(dir);
        int64_t at = 0;
        memcpy(&at, b, bn < sizeof at ? bn : sizeof at);
        dev_zone_offset(at);
        break;
    }
    case 7: {
        put("record", a, an);
        int here = open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        same_copy(here, a, an);
        close(here);
        if (dev_live(a, an, b, bn, c, cn)) CHECK(live.active && strlen(live.token) == bn);
        break;
    }
    default: {
        /* A provider command: arguments and settings are one a line. Starting
         * one is slow, so only some inputs go that far. */
        static unsigned turn;
        const char *program = ++turn % 16 ? "/bin/missing" : "/bin/true";
        struct child *child = dev_spawn_at(program, strlen(program), a, an, "/tmp", 4, b, bn, c, cn);
        if (child) {
            uint8_t out[64];
            dev_tool_lease(child, out, sizeof out);
            dev_frame(child, a, an);
            dev_signal(child, 2);
            for (int i = 0; i < 1000 && !dev_exited(child); ++i) usleep(1000);
            dev_reap(child);
        }
        CHECK(turn % 16 || !system("test -z \"$(ls -A | grep '^.turn-')\""));
    }
    }
    free(a); free(b); free(c);
    return 0;
}
