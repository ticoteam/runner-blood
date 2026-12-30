/* Links a turn's private home to folders that outlive the turn. */
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#endif
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

static int take(char *out, size_t cap, const char *text, size_t n) {
    if (!n || n >= cap || memchr(text, 0, n)) return 0;
    memcpy(out, text, n);
    out[n] = 0;
    return 1;
}

/* Every missing folder of an absolute path. One that is there stays as it is,
 * also when a person keeps it behind a link. */
static int make_folders(char *path) {
    struct stat info;
    char *at = path;
    do {
        at = strchr(at + 1, '/');
        if (at) *at = 0;
        int there = !stat(path, &info) || (!mkdir(path, 0700) && !stat(path, &info));
        if (at) *at = '/';
        if (!there || !S_ISDIR(info.st_mode)) return 0;
    } while (at);
    return 1;
}

/* The home belongs to the runner and is opened without following a link. A
 * link that is already right counts as done, because one turn can prepare its
 * home twice. Anything else under that name is left alone and refused. */
int32_t dev_keep_link(const char *home, size_t hn, const char *name, size_t nn, const char *target, size_t tn,
                      int32_t make) {
    char folder[PATH_MAX], leaf[NAME_MAX + 1], goal[PATH_MAX], now[PATH_MAX];
    if (!take(folder, sizeof folder, home, hn) || !take(leaf, sizeof leaf, name, nn) ||
        !take(goal, sizeof goal, target, tn) || goal[0] != '/' || strchr(leaf, '/')) return 0;
    if (make && !make_folders(goal)) return 0;
    int fd = open(folder, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return 0;
    int ok = !symlinkat(goal, fd, leaf);
    if (!ok && errno == EEXIST) {
        ssize_t n = readlinkat(fd, leaf, now, sizeof now);
        ok = n == (ssize_t)tn && !memcmp(now, goal, tn);
    }
    close(fd);
    return ok;
}

/* Make a name lead to another place in one step, so that whoever starts a
 * program through it finds the old place or the new one and never none. Only a
 * link is replaced: a file that a person put there stays. */
int32_t dev_point(const char *home, size_t hn, const char *name, size_t nn, const char *target, size_t tn) {
    char folder[PATH_MAX], leaf[NAME_MAX + 1], goal[PATH_MAX], fresh[NAME_MAX + 8];
    struct stat info;
    if (!take(folder, sizeof folder, home, hn) || !take(leaf, sizeof leaf, name, nn) ||
        !take(goal, sizeof goal, target, tn) || strchr(leaf, '/')) return 0;
    if (snprintf(fresh, sizeof fresh, ".%s.new", leaf) > NAME_MAX) return 0;
    int fd = open(folder, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0) return 0;
    int ok = fstatat(fd, leaf, &info, AT_SYMLINK_NOFOLLOW) ? errno == ENOENT : S_ISLNK(info.st_mode);
    if (ok) {
        /* A process that died between the two steps left its own. */
        unlinkat(fd, fresh, 0);
        ok = !symlinkat(goal, fd, fresh) && !renameat(fd, fresh, fd, leaf);
        if (ok) fsync(fd);
        else unlinkat(fd, fresh, 0);
    }
    close(fd);
    return ok;
}
