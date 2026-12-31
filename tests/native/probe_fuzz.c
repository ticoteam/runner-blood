/* What src/isolation/probe.c reads from folders, sockets, environments and process names. */
#include "../../src/isolation/probe.c"
#include "feed.h"

void dev_files_back(void) {}
int dev_own_group(pid_t pid) { return !setpgid(pid, pid) || getpgid(pid) == (pid ? pid : getpid()); }

int LLVMFuzzerInitialize(int *count, char ***words) {
    (void)count; (void)words;
    own_folder();
    return 0;
}

static void pair(int ends[2]) {
    CHECK(!socketpair(AF_UNIX, SOCK_STREAM, 0, ends));
    quiet_socket(ends[0]);
    quiet_socket(ends[1]);
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    struct feed f = {data, size};
    uint8_t which = next_byte(&f);
    size_t an, bn;
    char *a = part(&f, &an), *b = part(&f, &bn);
    char name[NAME_MAX + 1];
    switch (which % 8) {
    case 0: {
        /* A path reached only through folders, and never past a "..". */
        char path[PATH_MAX], leaf[NAME_MAX + 1], out[200];
        if (!text_of(path, sizeof path, a, an)) break;
        int dir = pinned_parent(path, leaf, sizeof leaf);
        if (dir >= 0) {
            CHECK(*leaf && !strchr(leaf, '/') && strcmp(leaf, ".") && strcmp(leaf, ".."));
            close(dir);
        }
        /* Small answers must say so and stay inside. A survey of all of /proc would take the whole run. */
        if (path[0] != '/') dev_disk_survey(a, an, out, bn < sizeof out ? bn : sizeof out);
        dev_disk_space(a, an, which & 8 ? 2 : 0);
        break;
    }
    case 1:
        if (text_of(name, sizeof name, a, an)) {
            char plain[40];
            plain_name(plain, sizeof plain, name);
            CHECK(*plain && strlen(plain) < sizeof plain && !strpbrk(plain, " \n\t()"));
            secret_name(name);
            dropped_setting(name);
        }
        break;
    case 2: {
        char *text = copy_bytes(a, an);
        char **list = split_nul(text, an, 1 + which / 8);
        size_t total = 0;
        for (char **at = list; list && *at; ++at) total += strlen(*at) + 1;
        CHECK(!list || total == (an ? an + 1 : 0));
        free(list);
        free(text);
        break;
    }
    case 3: {
        /* One line from a peer, then our own answer in the other direction. */
        int ends[2];
        pair(ends);
        char *out = malloc(bn);
        CHECK(an > 65536 || !an || send(ends[1], a, an, 0) == (ssize_t)an);
        shutdown(ends[1], SHUT_WR);
        uint64_t n = read_line(ends[0], out, bn, now_ms() + 100);
        CHECK(n == REFUSED || (n < bn && a[n] == '\n' && !memcmp(out, a, n)));
        int sent = send_line(ends[0], b, bn, now_ms() + 100);
        CHECK(!sent || !memchr(b, '\n', bn));
        free(out);
        close(ends[0]);
        close(ends[1]);
        break;
    }
    case 4: {
        /* The desk, given one question in two pieces. */
        int ends[2];
        pair(ends);
        if (desk.server < 0) {
            static const char at[] = "desk.sock";
            desk.server = dev_credential_listen(at, sizeof at - 1, 0, 0);
            CHECK(desk.server >= 0);
        }
        size_t cut = an ? (which / 8) * an / 32 : 0, cap = bn < 4096 ? bn : 4096;
        char *out = malloc(cap);
        seats[0].fd = ends[0];
        seats[0].id = ++desk_serial * DESK_SEATS;
        seats[0].until = now_ms() + 2000;
        uint64_t got = 0;
        if (cut) CHECK(send(ends[1], a, cut, 0) == (ssize_t)cut);
        got = dev_desk_next(out, cap);
        if (!got && seats[0].id && an > cut && send(ends[1], a + cut, an - cut, 0) > 0) got = dev_desk_next(out, cap);
        if (got) {
            size_t n = got & 0xffff;
            CHECK(n && n <= cap && !memcmp(out, a, n) && !memchr(out, '\n', n));
            dev_desk_answer(got >> 16, b, bn);
        }
        leave_seat(0);
        free(out);
        close(ends[1]);
        break;
    }
#ifdef __linux__
    case 5: {
        /* Any process may call itself anything, brackets and newlines included. */
        struct task t;
        char mine[16] = "";
        if (!text_of(mine, sizeof mine, a, an < sizeof mine ? an : sizeof mine - 1)) break;
        prctl(PR_SET_NAME, mine);
        CHECK(read_task(getpid(), &t) && t.pid == getpid() && t.parent == getppid() && !strpbrk(t.name, " \n"));
        break;
    }
#endif
    case 6: {
        char mark[200], group[PATH_MAX];
        if (text_of(mark, sizeof mark, a, an)) CHECK(*task_mark(getpid(), mark));
        if (text_of(group, sizeof group, b, bn)) in_cgroup(getpid(), group);
        break;
    }
    default: {
        /* A lease file of any length, read into any room. */
        FILE *file = fopen("lease", "w");
        CHECK(file && fwrite(a, 1, an, file) == an && !fclose(file));
        size_t cap = bn < 5000 ? bn : 5000;
        char *out = malloc(cap);
        uint64_t n = dev_credential_lease("lease", 5, out, cap);
        CHECK(n == (an < cap ? an : cap) && !memcmp(out, a, n));
        dev_credential_setting(b, bn, out, cap);
        free(out);
    }
    }
    free(a); free(b);
    return 0;
}
