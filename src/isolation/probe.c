/* Operating system calls for isolation, disk space and credentials. This file
 * only observes and acts. Every decision about what may be removed, signalled
 * or granted is made in Blood and passed in as an exact identity, which is
 * checked again here immediately before the action. */
#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <grp.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/un.h>
#include <netinet/in.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <linux/capability.h>
#include <sys/fsuid.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#endif
#ifdef __APPLE__
#include <sys/sysctl.h>
#endif

extern char **environ;
void dev_files_back(void); /* src/host.c */
int dev_own_group(pid_t pid); /* src/host.c */
#define REFUSED UINT64_MAX

/* The users of the bots, in users.c. */
int32_t dev_users_on(void);
int dev_users_foreign(uint32_t owner);
uint32_t dev_users_acting(void);

/* Whose files this process makes and may change now. */
static uid_t file_user(void) { return dev_users_acting() ? (uid_t)dev_users_acting() : geteuid(); }

/* The first group acts only on a private slot or a child created in the call. */

static int private_dir(int parent, const char *name) {
    if (mkdirat(parent, name, 0700) && errno != EEXIST) return -1;
    int fd = openat(parent, name, O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW | O_RDONLY);
    if (fd < 0) return -1;
    struct stat info;
    /* The bots' users pass through one that was opened for them. */
    if (fstat(fd, &info) || info.st_uid != geteuid() ||
        ((info.st_mode & 0777) != 0700 && !(dev_users_on() && (info.st_mode & 0777) == 0711))) {
        close(fd);
        return -1;
    }
    return fd;
}

/* Only a temporary fixture below the guarded cwd. Do not inspect account
 * names, host state directories or system-wide installation markers. */
int32_t dev_isolation_marker(int32_t foreign_owner) {
    struct stat parent, marker;
    int dir = open("base", O_DIRECTORY | O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (dir < 0) return 0;
    uid_t expected = geteuid();
    if (foreign_owner) expected ^= 1;
    int valid = !fstat(dir, &parent) && parent.st_uid == expected && !(parent.st_mode & 0022) &&
        !fstatat(dir, "cloud-machine.json", &marker, AT_SYMLINK_NOFOLLOW) &&
        S_ISREG(marker.st_mode) && !(marker.st_mode & 0022) && marker.st_nlink == 1 &&
        marker.st_uid == expected && marker.st_size <= 16384;
    close(dir);
    return valid;
}

int32_t dev_isolation_slot(uint64_t id, int32_t clean) {
    if (id < 10100 || id > 10163) return 0;
    int parent = private_dir(AT_FDCWD, "turn-homes");
    if (parent < 0) return 0;
    char name[20];
    snprintf(name, sizeof name, "%u", (unsigned)id);
    int home = private_dir(parent, name);
    int good = 0;
    if (home < 0) goto done;
    if (clean) {
        struct stat info;
        if (fstatat(home, "scratch", &info, AT_SYMLINK_NOFOLLOW) == 0) {
            if (!S_ISREG(info.st_mode) || info.st_uid != geteuid() || info.st_nlink != 1) goto done;
            if (unlinkat(home, "scratch", 0)) goto done;
        } else if (errno != ENOENT) goto done;
        good = unlinkat(parent, name, AT_REMOVEDIR) == 0;
    } else {
        int fd = openat(home, "scratch", O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
        if (fd < 0) goto done;
        good = write(fd, "test", 4) == 4;
        close(fd);
    }
done:
    if (home >= 0) close(home);
    close(parent);
    return good;
}

static int wait_for(int pid, int *status, int flags) {
    int result;
    do { result = waitpid(pid, status, flags); } while (result < 0 && errno == EINTR);
    return result;
}

static int limited_child(int dir) {
    struct rlimit file = {0, 0}, cpu = {2, 2}, actual;
    if (setrlimit(RLIMIT_CPU, &cpu) || setrlimit(RLIMIT_FSIZE, &file)) return 1;
    if (getrlimit(RLIMIT_CPU, &actual) || actual.rlim_cur != 2) return 2;
#ifdef __linux__
    struct rlimit space = {268435456, 268435456};
    if (setrlimit(RLIMIT_AS, &space) || getrlimit(RLIMIT_AS, &actual) || actual.rlim_cur != 268435456) return 3;
    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || prctl(PR_GET_NO_NEW_PRIVS, 0, 0, 0, 0) != 1) return 4;
#endif
    signal(SIGXFSZ, SIG_IGN);
    umask(002);
    int fd = openat(dir, "probe", O_CREAT | O_EXCL | O_NOFOLLOW | O_WRONLY, 0666);
    if (fd < 0) return 5;
    struct stat st;
    int ok = !fstat(fd, &st) && (st.st_mode & 0777) == 0664 && st.st_uid == geteuid();
    if (write(fd, "x", 1) != -1 || errno != EFBIG) ok = 0;
    close(fd);
    if (unlinkat(dir, "probe", 0)) ok = 0;
    return ok ? 0 : 6;
}

int32_t dev_isolation_limits(void) {
    int dir = private_dir(AT_FDCWD, "turn-homes");
    if (dir < 0) return 0;
    pid_t pid = fork();
    if (pid == 0) _exit(limited_child(dir));
    close(dir);
    int status;
    return pid > 0 && wait_for(pid, &status, 0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

int32_t dev_isolation_cleanup(void) {
    pid_t ids[2] = {0, 0};
    int status, ok = 0;
    for (int i = 0; i < 2; i++) {
        ids[i] = fork();
        if (ids[i] == 0) {
            signal(SIGTERM, SIG_DFL);
            signal(SIGALRM, SIG_DFL);
            alarm(5);
            if (!dev_own_group(0)) _exit(1);
            for (;;) pause();
        }
        if (ids[i] < 0 || !dev_own_group(ids[i])) goto finish;
    }
    if (kill(-ids[0], SIGKILL) || wait_for(ids[0], &status, 0) != ids[0]) goto finish;
    ids[0] = 0;
    ok = WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL && wait_for(ids[1], &status, WNOHANG) == 0;
finish:
    for (int i = 0; i < 2; i++) {
        if (ids[i] > 0 && wait_for(ids[i], &status, WNOHANG) == 0) {
            (void)kill(ids[i], SIGKILL);
            if (wait_for(ids[i], &status, 0) != ids[i]) ok = 0;
        }
    }
    return ok;
}

/* ---- Paths ---- */

static int text_of(char *out, size_t cap, const char *text, size_t n) {
    if (!n || n >= cap || memchr(text, 0, n)) return 0;
    memcpy(out, text, n);
    out[n] = 0;
    return 1;
}

/* A folder on the way. One that a bot's user may only pass through, as the one
 * that holds every bot's repositories, is opened for that alone. */
static int step_into(int dir, const char *name) {
    int next = openat(dir, name, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
#ifdef O_PATH
    if (next < 0 && errno == EACCES) next = openat(dir, name, O_PATH | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
#endif
    return next;
}

/* Opens the folder holding the last part of a path, following no symbolic
 * link on the way. The caller resolves a trusted root first. */
static int pinned_parent(const char *path, char *leaf, size_t cap) {
    int dir = open(*path == '/' ? "/" : ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dir < 0) return -1;
    const char *at = path;
    if (*at == '/') ++at;
    for (;;) {
        const char *end = strchr(at, '/');
        size_t len = end ? (size_t)(end - at) : strlen(at);
        if (!len || len >= cap || (len == 1 && at[0] == '.') || (len == 2 && at[0] == '.' && at[1] == '.')) break;
        memcpy(leaf, at, len);
        leaf[len] = 0;
        if (!end) return dir;
        int next = step_into(dir, leaf);
        close(dir);
        if (next < 0) return -1;
        dir = next;
        at = end + 1;
    }
    close(dir);
    return -1;
}

static uint64_t now_ms(void) {
    struct timespec now;
    if (clock_gettime(CLOCK_MONOTONIC, &now)) return 0;
    return (uint64_t)now.tv_sec * 1000 + (uint64_t)now.tv_nsec / 1000000;
}

static void pause_ms(uint64_t ms) {
    struct timespec left = {(time_t)(ms / 1000), (long)(ms % 1000) * 1000000};
    while (nanosleep(&left, &left) && errno == EINTR) {}
}

/* ---- Disk ---- */

/* 0 total bytes, 1 bytes this user may still write, 2 the volume number. */
uint64_t dev_disk_space(const char *path, size_t n, int32_t which) {
    char name[PATH_MAX];
    struct statvfs space;
    struct stat info;
    if (!text_of(name, sizeof name, path, n)) return REFUSED;
    if (which == 2) return stat(name, &info) ? REFUSED : (uint64_t)info.st_dev;
    if (statvfs(name, &space)) return REFUSED;
    uint64_t unit = space.f_frsize ? space.f_frsize : space.f_bsize;
    uint64_t blocks = which == 0 ? space.f_blocks : space.f_bavail;
    if (!unit || blocks > (REFUSED - 1) / unit) return REFUSED;
    return blocks * unit;
}

enum { SECRET = 1, MOUNTED = 2, LIVE = 4, CHECKOUT = 8, UNREADABLE = 16, TOO_MANY = 32, FOREIGN = 64 };
#define MOST_ENTRIES 500000u

struct survey { uint64_t bytes, newest, entries; unsigned blockers; dev_t device; uid_t owner; };

static int begins(const char *name, const char *prefix) {
    return !strncasecmp(name, prefix, strlen(prefix));
}

static int ends(const char *name, const char *suffix) {
    size_t n = strlen(name), s = strlen(suffix);
    return n >= s && !strcasecmp(name + n - s, suffix);
}

/* A name that could hold a sign-in, private key or browser profile. A false
 * match only keeps a file, so this errs on the side of keeping. */
static int secret_name(const char *name) {
    static const char *const whole[] = {"cookies", "login data", "local state", "auth.json", "hosts.yml",
        ".netrc", ".npmrc", ".pypirc", ".git-credentials", ".credentials.json", ".env"};
    static const char *const first[] = {"credentials", "id_rsa", "id_ed25519", "id_ecdsa", "id_dsa",
        ".env.", "tico-credential-"};
    static const char *const last[] = {".key", ".p12", ".pfx", ".keychain-db"};
    for (size_t i = 0; i < sizeof whole / sizeof *whole; ++i) if (!strcasecmp(name, whole[i])) return 1;
    for (size_t i = 0; i < sizeof first / sizeof *first; ++i) if (begins(name, first[i])) return 1;
    for (size_t i = 0; i < sizeof last / sizeof *last; ++i) if (ends(name, last[i])) return 1;
    return 0;
}

static int has_entry(int dir, const char *name) {
    struct stat info;
    return !fstatat(dir, name, &info, AT_SYMLINK_NOFOLLOW);
}

static void survey_entry(int parent, const char *name, unsigned depth, struct survey *s) {
    struct stat info;
    if (fstatat(parent, name, &info, AT_SYMLINK_NOFOLLOW)) { s->blockers |= UNREADABLE; return; }
    if (++s->entries > MOST_ENTRIES || depth > 100) { s->blockers |= TOO_MANY; return; }
    if (info.st_dev != s->device) { s->blockers |= MOUNTED; return; }
    if (info.st_uid != s->owner) s->blockers |= FOREIGN;
    if (info.st_mtime > 0 && (uint64_t)info.st_mtime > s->newest) s->newest = (uint64_t)info.st_mtime;
    if (S_ISDIR(info.st_mode) || info.st_nlink == 1) s->bytes += (uint64_t)info.st_blocks * 512;
    if (S_ISLNK(info.st_mode)) return;
    if (secret_name(name)) s->blockers |= SECRET;
    if (S_ISREG(info.st_mode)) {
        if (!strcmp(name, ".git")) s->blockers |= CHECKOUT;
        return;
    }
    if (!S_ISDIR(info.st_mode)) { s->blockers |= LIVE; return; }
    int fd = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    struct stat opened;
    if (fd < 0 || fstat(fd, &opened) || opened.st_ino != info.st_ino || opened.st_dev != info.st_dev) {
        if (fd >= 0) close(fd);
        s->blockers |= UNREADABLE;
        return;
    }
    if (has_entry(fd, ".git") || (has_entry(fd, "HEAD") && has_entry(fd, "objects") && has_entry(fd, "refs")))
        s->blockers |= CHECKOUT;
    DIR *dir = fdopendir(fd);
    if (!dir) { close(fd); s->blockers |= UNREADABLE; return; }
    struct dirent *entry;
    while (!(s->blockers & TOO_MANY)) {
        errno = 0;
        entry = readdir(dir);
        if (!entry) { if (errno) s->blockers |= UNREADABLE; break; }
        if (strcmp(entry->d_name, ".") && strcmp(entry->d_name, ".."))
            survey_entry(dirfd(dir), entry->d_name, depth + 1, s);
    }
    closedir(dir);
}

/* A bind mount can share its volume number with the folder around it, so on
 * Linux the mount table decides too. Escaped names count as mounted. */
static int mounted_below(const char *path) {
#ifdef __linux__
    char full[PATH_MAX];
    if (!realpath(path, full)) return 1;
    size_t size = strlen(full);
    if (strpbrk(full, " \t\n\\")) return 1;
    FILE *table = fopen("/proc/self/mountinfo", "re");
    if (!table) return 1;
    char line[8192];
    int found = 0;
    while (!found && fgets(line, sizeof line, table)) {
        char at[PATH_MAX];
        if (sscanf(line, "%*s %*s %*s %*s %4095s", at) != 1) continue;
        found = !strncmp(at, full, size) && (!at[size] || at[size] == '/');
    }
    fclose(table);
    return found;
#else
    (void)path;
    return 0;
#endif
}

static int survey_at(int parent, const char *leaf, const char *path, struct survey *s, struct stat *root) {
    memset(s, 0, sizeof *s);
    if (fstatat(parent, leaf, root, AT_SYMLINK_NOFOLLOW)) return 0;
    if (S_ISLNK(root->st_mode)) return 0;
    struct stat around;
    if (fstat(parent, &around)) return 0;
    s->device = root->st_dev;
    s->owner = file_user();
    if (around.st_dev != root->st_dev || mounted_below(path)) s->blockers |= MOUNTED;
    survey_entry(parent, leaf, 0, s);
    return 1;
}

/* Writes "device inode bytes newest entries blockers". */
uint64_t dev_disk_survey(const char *path, size_t n, char *out, size_t cap) {
    char name[PATH_MAX], leaf[NAME_MAX + 1];
    if (!text_of(name, sizeof name, path, n)) return REFUSED;
    int parent = pinned_parent(name, leaf, sizeof leaf);
    if (parent < 0) return REFUSED;
    struct survey s;
    struct stat root;
    int ok = survey_at(parent, leaf, name, &s, &root);
    close(parent);
    if (!ok) return REFUSED;
    int size = snprintf(out, cap, "%llu %llu %llu %llu %llu %u", (unsigned long long)root.st_dev,
        (unsigned long long)root.st_ino, (unsigned long long)s.bytes, (unsigned long long)s.newest,
        (unsigned long long)s.entries, s.blockers);
    return size > 0 && (size_t)size < cap ? (uint64_t)size : REFUSED;
}

#ifdef __linux__
/* 1 the link points at or below the folder, 0 it does not, -1 unreadable. */
static int link_below(int dir, const char *name, const char *folder, size_t size) {
    char target[PATH_MAX];
    ssize_t n = readlinkat(dir, name, target, sizeof target - 1);
    if (n < 0) return errno == EACCES || errno == EPERM ? -1 : 0;
    target[n] = 0;
    return !strncmp(target, folder, size) && (!target[size] || target[size] == '/' || target[size] == ' ');
}
#endif

#ifdef __linux__
/* The user's service manager and its helper hold rights this process lacks, so
 * nobody may read what they use. Neither ever works inside a cache, and they
 * run on every computer where the runner is a user service. */
static int service_manager(int pid) {
    char name[32];
    int fd = openat(pid, "comm", O_RDONLY | O_CLOEXEC);
    ssize_t n = fd >= 0 ? read(fd, name, sizeof name - 1) : -1;
    if (fd >= 0) close(fd);
    name[n > 0 ? n : 0] = 0;
    return !strcmp(name, "systemd\n") || !strcmp(name, "(sd-pam)\n");
}
#endif

#ifdef __linux__
/* Whether one process uses the folder: 1 yes, 0 no or gone, -1 unreadable. */
static int held_by(int all, const char *number, const char *full, size_t size) {
    int answer = 0, pid = openat(all, number, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    struct stat info;
    if (pid < 0) return 0;
    int known = !fstat(pid, &info), mine = known && info.st_uid == file_user();
    /* Where the runner is no root, only a bot's own user sees where its
     * programs work. */
    int other = known && !mine && dev_users_on() == 2 && dev_users_acting() && dev_users_foreign(info.st_uid);
    uid_t before = other ? (uid_t)setfsuid(info.st_uid) : 0;
    mine = (mine || other) && !service_manager(pid);
    static const char *const links[] = {"cwd", "root", "exe"};
    for (int i = 0; i < 3 && answer != 1; ++i) {
        int used = link_below(pid, links[i], full, size);
        if (used == 1 || (used < 0 && mine)) answer = used;
    }
    int fds = openat(pid, "fd", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    DIR *open_files = fds >= 0 ? fdopendir(fds) : NULL;
    if (!open_files) {
        if (fds >= 0) close(fds);
        else if (mine && errno == EACCES && answer != 1) answer = -1;
    } else {
        struct dirent *file;
        while (answer != 1 && (file = readdir(open_files)))
            if (file->d_name[0] != '.' && link_below(fds, file->d_name, full, size) == 1) answer = 1;
        closedir(open_files);
    }
    int map = answer == 1 ? -1 : openat(pid, "maps", O_RDONLY | O_CLOEXEC);
    FILE *maps = map >= 0 ? fdopen(map, "r") : NULL;
    if (maps) {
        char line[PATH_MAX + 256];
        while (answer != 1 && fgets(line, sizeof line, maps)) {
            char *at = strchr(line, '/');
            if (at && !strncmp(at, full, size) && strchr("/ \n", at[size])) answer = 1;
        }
        fclose(maps);
    } else if (map >= 0) close(map);
    if (other) setfsuid(before);
    close(pid);
    return answer;
}
#endif

static int32_t held_now(const char *path, size_t n) {
#ifdef __linux__
    char name[PATH_MAX], full[PATH_MAX];
    if (!text_of(name, sizeof name, path, n) || !realpath(name, full)) return -1;
    size_t size = strlen(full);
    DIR *all = opendir("/proc");
    if (!all) return -1;
    int answer = 0;
    struct dirent *entry;
    while (answer != 1 && (entry = readdir(all))) {
        if (!isdigit((unsigned char)entry->d_name[0])) continue;
        /* While a process starts another program nobody may look into it. That
         * is over at once, and among many such processes one is always there. */
        int used = held_by(dirfd(all), entry->d_name, full, size);
        for (int tries = 0; used < 0 && tries < 20; ++tries) {
            struct timespec pause = {.tv_nsec = 200000};
            nanosleep(&pause, NULL);
            used = held_by(dirfd(all), entry->d_name, full, size);
        }
        if (used) answer = used;
    }
    closedir(all);
    return answer;
#else
    (void)path; (void)n;
    return -1;
#endif
}

/* Whether a running process uses the folder: 1 yes, 0 no, -1 unknown. Only
 * Linux can answer. Unknown must keep the folder, and is asked again, each time
 * of every process. */
int32_t dev_disk_held(const char *path, size_t n) {
    int32_t answer = held_now(path, n);
#ifdef __linux__
    for (int tries = 0; answer < 0 && tries < 20; ++tries) {
        struct timespec pause = {.tv_nsec = 5000000};
        nanosleep(&pause, NULL);
        answer = held_now(path, n);
    }
#endif
    return answer;
}

static int remove_entry(int parent, const char *name, dev_t device, unsigned depth) {
    struct stat info, opened;
    if (depth > 100 || fstatat(parent, name, &info, AT_SYMLINK_NOFOLLOW) || info.st_dev != device) return 0;
    if (!S_ISDIR(info.st_mode)) return !unlinkat(parent, name, 0);
    int fd = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return 0;
    if (fstat(fd, &opened) || opened.st_dev != device || opened.st_ino != info.st_ino || opened.st_uid != file_user() ||
        ((opened.st_mode & 0700) != 0700 && fchmod(fd, 0700))) { close(fd); return 0; }
    DIR *dir = fdopendir(fd);
    if (!dir) { close(fd); return 0; }
    int ok = 1;
    struct dirent *entry;
    while (ok && (entry = readdir(dir)))
        if (strcmp(entry->d_name, ".") && strcmp(entry->d_name, ".."))
            ok = remove_entry(dirfd(dir), entry->d_name, device, depth + 1);
    closedir(dir);
    return ok && !unlinkat(parent, name, AT_REMOVEDIR);
}

/* Removes exactly the surveyed folder, and only if nothing in it is protected
 * or newer than the cutoff. The folder first leaves its public name, so no
 * new process can enter it by path, and is put back if one already has.
 * With assume_free the caller vouches that no process uses it: only the
 * synthetic fixture does that, where the platform cannot answer. */
uint64_t dev_disk_remove(const char *path, size_t n, uint64_t device, uint64_t inode, uint64_t cutoff,
                         int32_t assume_free) {
    char name[PATH_MAX], leaf[NAME_MAX + 1], aside[96], moved[PATH_MAX + 96];
    if (!text_of(name, sizeof name, path, n)) return REFUSED;
    int parent = pinned_parent(name, leaf, sizeof leaf);
    if (parent < 0) return REFUSED;
    struct survey s;
    struct stat root, now;
    uint64_t freed = REFUSED;
    if (!survey_at(parent, leaf, name, &s, &root) || (uint64_t)root.st_dev != device ||
        (uint64_t)root.st_ino != inode || s.blockers || s.newest > cutoff) goto done;
    snprintf(aside, sizeof aside, ".tico-removing-%ld-%llu", (long)getpid(), (unsigned long long)inode);
    if (has_entry(parent, aside) || renameat(parent, leaf, parent, aside)) goto done;
    const char *slash = strrchr(name, '/');
    int prefix = slash ? (int)(slash - name) + 1 : 0;
    int size = snprintf(moved, sizeof moved, "%.*s%s", prefix, name, aside);
    int held = size > 0 && size < PATH_MAX ? dev_disk_held(moved, (size_t)size) : -1;
    if (held < 0 && assume_free) held = 0;
    int same = !fstatat(parent, aside, &now, AT_SYMLINK_NOFOLLOW) && now.st_ino == root.st_ino && now.st_dev == root.st_dev;
    if (held || !same) {
        if (!has_entry(parent, leaf)) (void)renameat(parent, aside, parent, leaf);
        goto done;
    }
    if (remove_entry(parent, aside, root.st_dev, 0)) freed = s.bytes;
done:
    close(parent);
    return freed;
}

/* An advisory lock shared by every runner process on this computer. The lock
 * ends with its descriptor, so a crash never leaves one behind. */
int32_t dev_lock_take(const char *path, size_t n, uint64_t timeout) {
    char name[PATH_MAX], leaf[NAME_MAX + 1];
    struct stat info;
    if (timeout > 60000 || !text_of(name, sizeof name, path, n)) return -1;
    int parent = pinned_parent(name, leaf, sizeof leaf);
    if (parent < 0) return -1;
    int fd = openat(parent, leaf, O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
    close(parent);
    if (fd < 0) return -1;
    uint64_t deadline = now_ms() + timeout;
    if (!fstat(fd, &info) && S_ISREG(info.st_mode) && info.st_nlink == 1 && info.st_uid == file_user())
        for (;;) {
            if (!flock(fd, LOCK_EX | LOCK_NB)) return fd;
            if ((errno != EWOULDBLOCK && errno != EINTR) || now_ms() >= deadline) break;
            pause_ms(20);
        }
    close(fd);
    return -1;
}

void dev_lock_free(int32_t lock) { if (lock > 2) close(lock); }

/* ---- Identity ---- */

uint64_t dev_identity(int32_t group) { return group ? (uint64_t)getegid() : (uint64_t)geteuid(); }

#ifdef __linux__
/* A change of user clears what a process may do now, and leaves what it may
 * pass on. Both go, whatever started the runner. */
static int drop_capabilities(void) {
    struct __user_cap_header_struct header = {_LINUX_CAPABILITY_VERSION_3, 0};
    struct __user_cap_data_struct none[_LINUX_CAPABILITY_U32S_3];
    memset(none, 0, sizeof none);
    return !prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0) && !syscall(SYS_capset, &header, none);
}
#endif

/* Leaves root for good. Fails unless the old identity is unreachable. */
static int become(uid_t uid, gid_t gid, const gid_t *more, size_t count) {
    if (!uid || !gid || setgroups(count, more) || setgid(gid) || setuid(uid)) return 0;
    if (getuid() != uid || geteuid() != uid || getgid() != gid || getegid() != gid) return 0;
#ifdef __linux__
    uid_t real, effective, saved;
    gid_t group, effective_group, saved_group;
    if (getresuid(&real, &effective, &saved) || getresgid(&group, &effective_group, &saved_group) ||
        saved != uid || saved_group != gid || getgroups(0, NULL) != (int)count || !drop_capabilities()) return 0;
#endif
    return setuid(0) != 0 && setgid(0) != 0;
}
int dev_leave_root(uint32_t uid, uint32_t gid, const gid_t *more, size_t count) { return become(uid, gid, more, count); }

struct handover { uint64_t changed, kept; };
#define MOST_ADOPTED 1000000u

/* What must not change hands keeps its owner, is counted, and does not stop
 * the rest. A file with a second name could be somebody else's: Git and
 * package stores share their files that way. An entry that is swapped while
 * this runs no longer matches what was looked at, so it stays as well. */
static int adopt_entry(int parent, const char *name, dev_t device, uid_t uid, gid_t gid, int shared,
                       unsigned depth, struct handover *count) {
    struct stat info, opened;
    if (count->changed + count->kept >= MOST_ADOPTED) return 0;
    if (fstatat(parent, name, &info, AT_SYMLINK_NOFOLLOW)) return errno == ENOENT;
    if (S_ISLNK(info.st_mode)) return 1;
    int folder = S_ISDIR(info.st_mode);
    int fd = -1;
    if (depth <= 64 && info.st_dev == device && (folder || (S_ISREG(info.st_mode) && info.st_nlink == 1)))
        fd = openat(parent, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC | (folder ? O_DIRECTORY : 0));
    if (fd < 0 || fstat(fd, &opened) || opened.st_ino != info.st_ino || opened.st_dev != device ||
        (!folder && opened.st_nlink != 1)) {
        if (fd >= 0) close(fd);
        ++count->kept;
        return 1;
    }
    int ok = !uid || geteuid() || !fchown(fd, uid, gid);
    if (ok) {
        mode_t mode = info.st_mode & 0777;
        mode = shared ? mode | 0060 | (mode & 0100 ? 0010 : 0) : mode & 0700;
        if (folder && shared) {
            /* New files keep the group. Only its members may set this bit. */
            gid_t group = uid && geteuid() == 0 ? gid : info.st_gid;
            mode |= 0770 | (geteuid() == 0 || group == getegid() ? S_ISGID : 0);
        }
        ok = !fchmod(fd, mode);
    }
    ++count->changed;
    if (!folder || !ok) { close(fd); return ok; }
    DIR *dir = fdopendir(fd);
    if (!dir) { close(fd); return 0; }
    struct dirent *entry;
    while (ok && (entry = readdir(dir)))
        if (strcmp(entry->d_name, ".") && strcmp(entry->d_name, ".."))
            ok = adopt_entry(dirfd(dir), entry->d_name, device, uid, gid, shared, depth + 1, count);
    closedir(dir);
    return ok;
}

/* Hands a tree to a bot user, or only fixes its permissions when this process
 * is not root. Shared trees stay writable by the group. Returns the entries
 * left as they were << 32 | the entries handed over. */
uint64_t dev_tree_adopt(const char *path, size_t n, uint64_t uid, uint64_t gid, int32_t shared) {
    char name[PATH_MAX], leaf[NAME_MAX + 1];
    if (uid >= UINT32_MAX || gid >= UINT32_MAX || (uid && !gid) || !text_of(name, sizeof name, path, n)) return REFUSED;
    int parent = pinned_parent(name, leaf, sizeof leaf);
    if (parent < 0) return REFUSED;
    struct stat root;
    struct handover count = {0, 0};
    int ok = !fstatat(parent, leaf, &root, AT_SYMLINK_NOFOLLOW) && S_ISDIR(root.st_mode) &&
        adopt_entry(parent, leaf, root.st_dev, (uid_t)uid, (gid_t)gid, shared, 0, &count) && count.changed;
    close(parent);
    return ok ? count.kept << 32 | count.changed : REFUSED;
}

/* ---- Launch ---- */

static char **split_nul(char *text, size_t n, int most) {
    char **list = calloc((size_t)most + 1, sizeof *list);
    if (!list) return NULL;
    int count = 0;
    for (size_t start = 0, i = 0; n && i <= n; ++i) {
        if (i < n && text[i]) continue;
        if (count == most) { free(list); return NULL; }
        list[count++] = text + start;
        start = i + 1;
    }
    return list;
}

static char *copy_bytes(const char *text, size_t n) {
    char *copy = malloc(n + 1);
    if (!copy) return NULL;
    if (n) memcpy(copy, text, n);
    copy[n] = 0;
    return copy;
}

static void close_above(int last) {
    struct rlimit most;
    int end = getrlimit(RLIMIT_NOFILE, &most) || most.rlim_cur > 65536 ? 65536 : (int)most.rlim_cur;
    for (int fd = last + 1; fd < end; ++fd) close(fd);
}

/* Runs one program with exactly the given environment in its own session.
 * A nonzero uid needs root and is dropped to before the program starts.
 * Returns exit status << 32 | output length. */
uint64_t dev_isolated_run(const char *cwd, size_t cn, const char *args, size_t an, const char *env, size_t en,
                          uint64_t uid, uint64_t gid, uint64_t timeout, char *out, size_t cap) {
    char folder[PATH_MAX];
    if (!text_of(folder, sizeof folder, cwd, cn) || !an || args[0] != '/' || an > 131072 || en > 262144 ||
        uid >= UINT32_MAX || gid >= UINT32_MAX || !timeout || timeout > 600000 || cap > UINT32_MAX) return REFUSED;
    if (uid && geteuid()) return REFUSED;
    char *arg_text = copy_bytes(args, an), *env_text = copy_bytes(env, en);
    char **argv = arg_text ? split_nul(arg_text, an, 1024) : NULL;
    char **envp = env_text ? split_nul(env_text, en, 1024) : NULL;
    int pipes[2] = {-1, -1};
    uint64_t answer = REFUSED;
    pid_t pid = -1;
    if (argv && envp && !pipe(pipes)) pid = fork();
    if (pid == 0) {
        int null = open("/dev/null", O_RDWR);
        if (null < 0 || setsid() < 0 || dup2(null, 0) < 0 || dup2(pipes[1], 1) < 0 || dup2(null, 2) < 0) _exit(125);
        close_above(2);
        for (int s = 1; s < 32; ++s) if (s != SIGKILL && s != SIGSTOP) signal(s, SIG_DFL);
        sigset_t none;
        sigemptyset(&none);
        sigprocmask(SIG_SETMASK, &none, NULL);
        umask(002);
        /* The bot user's folder can lie below ones it may not enter. It is
         * opened before the change and entered as the bot user after it. */
        int place = open(folder, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        if (uid && !become((uid_t)uid, (gid_t)gid, NULL, 0)) _exit(125);
#ifdef __linux__
        if (uid && prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0)) _exit(125);
#endif
        if (uid ? place < 0 || fchdir(place) : chdir(folder)) _exit(126);
        dev_files_back();
        execve(argv[0], argv, envp);
        _exit(127);
    }
    if (pipes[1] >= 0) close(pipes[1]);
    if (pid > 0) {
        uint64_t deadline = now_ms() + timeout;
        size_t used = 0;
        int ended = 0, full = 0;
        fcntl(pipes[0], F_SETFL, O_NONBLOCK);
        for (;;) {
            /* A background child can keep the pipe open. The program's own
             * end decides, and what it already wrote is still read. */
            siginfo_t state;
            memset(&state, 0, sizeof state);
            if (!ended && !waitid(P_PID, (id_t)pid, &state, WEXITED | WNOHANG | WNOWAIT) && state.si_pid == pid) ended = 1;
            char extra;
            ssize_t got = used < cap ? read(pipes[0], out + used, cap - used) : read(pipes[0], &extra, 1);
            if (got > 0 && used == cap) { full = 1; break; }
            if (got > 0) { used += (size_t)got; continue; }
            if (ended || now_ms() >= deadline) break;
            struct pollfd wait = {pipes[0], POLLIN, 0};
            if (got == 0) pause_ms(10); else poll(&wait, 1, 20);
        }
        /* The unreaped leader still holds its number, so the group is ours. */
        kill(-pid, SIGKILL);
        int status = 0;
        if (wait_for(pid, &status, 0) == pid && ended && !full && WIFEXITED(status))
            answer = (uint64_t)WEXITSTATUS(status) << 32 | used;
        else if (ended && !full && WIFSIGNALED(status)) answer = (uint64_t)(128 + WTERMSIG(status)) << 32 | used;
    }
    if (pipes[0] >= 0) close(pipes[0]);
    free(argv); free(envp); free(arg_text); free(env_text);
    return answer;
}

/* ---- Processes ---- */

struct task { pid_t pid, parent, group, session; uid_t uid; uint64_t start; int zombie; char name[40]; };

static void plain_name(char *out, size_t cap, const char *name) {
    size_t n = 0;
    for (; name[n] && n + 1 < cap; ++n)
        out[n] = isalnum((unsigned char)name[n]) || strchr("._+-", name[n]) ? name[n] : '_';
    if (!n) out[n++] = '_';
    out[n] = 0;
}

#ifdef __linux__
static int read_task(pid_t pid, struct task *t) {
    char path[64], line[2048];
    snprintf(path, sizeof path, "/proc/%d", (int)pid);
    struct stat info;
    if (stat(path, &info)) return 0;
    snprintf(path, sizeof path, "/proc/%d/stat", (int)pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    ssize_t n = read(fd, line, sizeof line - 1);
    close(fd);
    if (n <= 0) return 0;
    line[n] = 0;
    char *name = strchr(line, '('), *end = strrchr(line, ')');
    if (!name || !end || end < name) return 0;
    *end = 0;
    char state;
    int parent, group, session;
    unsigned long long start;
    if (sscanf(end + 1, " %c %d %d %d %*d %*d %*u %*u %*u %*u %*u %*u %*u %*d %*d %*d %*d %*d %*d %llu",
               &state, &parent, &group, &session, &start) != 5) return 0;
    *t = (struct task){.pid = pid, .parent = parent, .group = group, .session = session, .uid = info.st_uid,
        .start = start, .zombie = state == 'Z' || state == 'X'};
    plain_name(t->name, sizeof t->name, name + 1);
    return 1;
}

static char *task_environment(pid_t pid, size_t *size) {
    char path[64];
    snprintf(path, sizeof path, "/proc/%d/environ", (int)pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return NULL;
    size_t cap = 1048576, used = 0;
    char *text = malloc(cap + 1);
    ssize_t got = 0;
    while (text && used < cap && (got = read(fd, text + used, cap - used)) > 0) used += (size_t)got;
    close(fd);
    if (!text || got < 0 || !used) { free(text); return NULL; }
    text[used] = 0;
    *size = used;
    return text;
}
#elif defined(__APPLE__)
static void fill_task(const struct kinfo_proc *row, struct task *t) {
    pid_t pid = row->kp_proc.p_pid;
    /* The system names no session for a process that has ended but that its
     * parent has not collected yet. One such process must not spoil the table. */
    pid_t session = getsid(pid);
    *t = (struct task){.pid = pid, .parent = row->kp_eproc.e_ppid, .group = row->kp_eproc.e_pgid,
        .session = session < 0 ? 0 : session, .uid = row->kp_eproc.e_ucred.cr_uid, .zombie = row->kp_proc.p_stat == SZOMB,
        .start = (uint64_t)row->kp_proc.p_starttime.tv_sec * 1000000 + (uint64_t)row->kp_proc.p_starttime.tv_usec};
    plain_name(t->name, sizeof t->name, row->kp_proc.p_comm);
}

static int read_task(pid_t pid, struct task *t) {
    int key[4] = {CTL_KERN, KERN_PROC, KERN_PROC_PID, pid};
    struct kinfo_proc row;
    size_t size = sizeof row;
    if (sysctl(key, 4, &row, &size, NULL, 0) || size != sizeof row) return 0;
    fill_task(&row, t);
    return 1;
}

/* Arguments come first and are skipped by count. The system hides the
 * environment of its own programs, which then reads as unknown. */
static char *task_environment(pid_t pid, size_t *size) {
    int key[3] = {CTL_KERN, KERN_PROCARGS2, pid};
    size_t cap = 1048576;
    char *text = malloc(cap + 1);
    if (!text || sysctl(key, 3, text, &cap, NULL, 0) || cap <= sizeof(int)) { free(text); return NULL; }
    int left;
    memcpy(&left, text, sizeof left);
    size_t at = sizeof left;
    while (at < cap && text[at]) ++at;
    while (at < cap && !text[at]) ++at;
    for (; left > 0 && at < cap; --left) { while (at < cap && text[at]) ++at; ++at; }
    if (at >= cap || !text[at]) { free(text); return NULL; }
    memmove(text, text + at, cap - at);
    *size = cap - at;
    text[*size] = 0;
    return text;
}
#endif

/* Whether a list with a space between its words has this one. */
static int listed(const char *words, const char *word) {
    size_t size = strlen(word);
    for (const char *at = words; size && *at;) {
        size_t n = strcspn(at, " ");
        if (n == size && !memcmp(at, word, n)) return 1;
        at += n + (at[n] == ' ');
    }
    return 0;
}

/* "own" one of these turns' marks, "other" another turn's or another user's process,
 * "none" readable without one, "unread" when the system did not say. */
static const char *task_mark(pid_t pid, const char *mark) {
    static const char key[] = "TICO_TURN_MARK=";
    size_t size = 0;
    char *text = task_environment(pid, &size);
    if (!text) return "unread";
    const char *answer = "none";
    for (size_t at = 0; at < size; at += strlen(text + at) + 1) {
        if (strncmp(text + at, key, sizeof key - 1)) continue;
        answer = listed(mark, text + at + sizeof key - 1) ? "own" : "other";
        break;
    }
    free(text);
    return answer;
}

#ifdef __linux__
static int named_scope(const char *path, const char *name, size_t size) {
    for (const char *at = memmem(path, strlen(path), name, size); at; at = memmem(at + 1, strlen(at + 1), name, size)) {
        const char *rest = at + size;
        if (at == path || at[-1] != '/' || *rest != '-') continue;
        size_t digits = strspn(rest + 1, "0123456789");
        if (digits && !strncmp(rest + 1 + digits, ".scope", 6) && strchr("/\n", rest[7 + digits])) return 1;
    }
    return 0;
}
#endif

/* A full path is that cgroup or one below it. Anything else is a list of names,
 * each the start of a scope's name, which goes on with the number of its first
 * process. */
static int in_cgroup(pid_t pid, const char *group) {
#ifdef __linux__
    size_t size = strlen(group);
    if (!size) return 0;
    char path[64], line[PATH_MAX];
    snprintf(path, sizeof path, "/proc/%d/cgroup", (int)pid);
    FILE *file = fopen(path, "re");
    int found = 0;
    while (file && !found && fgets(line, sizeof line, file)) {
        char *at = strchr(line, ':');
        at = at ? strchr(at + 1, ':') : NULL;
        if (at && *group == '/') found = !strncmp(at + 1, group, size) && strchr("/\n", at[1 + size]);
        for (const char *name = group; at && *group != '/' && !found && *name;) {
            size_t n = strcspn(name, " ");
            found = n && named_scope(at + 1, name, n);
            name += n + (name[n] == ' ');
        }
    }
    if (file) fclose(file);
    return found;
#else
    (void)pid; (void)group;
    return 0;
#endif
}

static int table_row(FILE *out, const struct task *t, const char *mark, const char *group, uint64_t uid) {
    int asked = mark && !t->zombie && (uint64_t)t->uid == uid;
    return fprintf(out, "%d %d %d %d %u %llu %d %d %s %s\n", (int)t->pid, (int)t->parent, (int)t->group,
        (int)t->session, (unsigned)t->uid, (unsigned long long)t->start, t->zombie,
        asked && in_cgroup(t->pid, group), asked ? task_mark(t->pid, mark) : "other", t->name) > 0;
}

static int write_table(FILE *out, const char *mark, const char *group, uint64_t uid, int whole) {
    int ok = 1;
#ifdef __linux__
    DIR *all = opendir("/proc");
    if (!all) return 0;
    struct dirent *entry;
    while (ok && (entry = readdir(all))) {
        struct task t;
        int pid = atoi(entry->d_name);
        if (pid <= 0) continue;
        if (!whole) {
            /* Asking who owns a process is a small part of reading it, and
             * most of a computer's processes are the system's. */
            struct stat info;
            if (fstatat(dirfd(all), entry->d_name, &info, 0) || (uint64_t)info.st_uid != uid) continue;
        }
        if (read_task(pid, &t)) ok = table_row(out, &t, mark, group, uid);
    }
    closedir(all);
#elif defined(__APPLE__)
    int key[3] = {CTL_KERN, KERN_PROC, KERN_PROC_ALL};
    size_t size = 0;
    struct kinfo_proc *rows = NULL;
    /* Processes that start between the two calls can outgrow the room. */
    for (int tries = 0; !rows && tries < 5; ++tries) {
        if (sysctl(key, 3, NULL, &size, NULL, 0)) return 0;
        size += size / 4;
        rows = malloc(size);
        if (!rows) return 0;
        if (!sysctl(key, 3, rows, &size, NULL, 0)) break;
        int full = errno == ENOMEM;
        free(rows);
        rows = NULL;
        if (!full) return 0;
    }
    if (!rows) return 0;
    for (size_t i = 0; ok && i < size / sizeof *rows; ++i) {
        struct task t;
        size_t before = 0;
        /* A process that ends during the call is listed among the living and
         * again among the dead. */
        while (before < i && rows[before].kp_proc.p_pid != rows[i].kp_proc.p_pid) ++before;
        if (before < i) continue;
        fill_task(&rows[i], &t);
        if (t.pid > 0 && (whole || (uint64_t)t.uid == uid)) ok = table_row(out, &t, mark, group, uid);
    }
    free(rows);
#endif
    return ok && !fflush(out);
}

/* One line per process: pid parent group session uid start zombie tracked
 * mark name. Unless the whole table is asked for, only this user's processes
 * are in it. Root in a container often cannot read another user's
 * environment, so a child reads the table as the bot user instead. */
uint64_t dev_process_table(const char *mark, size_t mn, const char *cgroup, size_t gn, uint64_t uid, uint64_t gid,
                           uint64_t whole, char *out, size_t cap) {
    static char wanted[65536], group[65536];
    group[0] = 0;
    if (!text_of(wanted, sizeof wanted, mark, mn) || (gn && !text_of(group, sizeof group, cgroup, gn)) ||
        uid >= UINT32_MAX || gid >= UINT32_MAX) return REFUSED;
    int pipes[2];
    if (pipe(pipes)) return REFUSED;
    pid_t pid = fork();
    if (pid == 0) {
        close(pipes[0]);
        alarm(10);
        if (uid != geteuid() && !become((uid_t)uid, (gid_t)gid, NULL, 0)) _exit(1);
        FILE *file = fdopen(pipes[1], "w");
        _exit(file && write_table(file, wanted, group, uid, whole != 0) ? 0 : 1);
    }
    close(pipes[1]);
    size_t used = 0;
    ssize_t got = 0;
    while (pid > 0 && used < cap) {
        got = read(pipes[0], out + used, cap - used);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) break;
        used += (size_t)got;
    }
    close(pipes[0]);
    int status;
    if (pid < 0 || wait_for(pid, &status, 0) != pid || !WIFEXITED(status) || WEXITSTATUS(status) || got < 0 || used == cap)
        return REFUSED;
    return used;
}

/* A pressure snapshot needs only process identities and ancestry. Do not
 * read environments, cgroups or arguments of unrelated processes. */
uint64_t dev_pressure_table(char *out, size_t cap) {
#ifdef __linux__
    FILE *file = fmemopen(out, cap, "w");
    if (!file) return REFUSED;
    int ok = write_table(file, NULL, "", 0, 1) && fflush(file) == 0 && !ferror(file);
    long used = ftell(file);
    if (fclose(file) || !ok || used < 0 || (size_t)used >= cap) return REFUSED;
    return (uint64_t)used;
#else
    (void)out;
    (void)cap;
    return REFUSED;
#endif
}

/* Signals one exact process: 1 sent, 0 already gone, -1 refused. */
int32_t dev_process_signal(uint64_t pid, uint64_t start, uint64_t uid, int32_t signal_number) {
    if (pid <= 1 || pid > INT32_MAX || (pid_t)pid == getpid() || (pid_t)pid == getppid() ||
        (signal_number != SIGTERM && signal_number != SIGKILL)) return -1;
    if (geteuid() && uid != geteuid()) return -1;
    struct task t;
#ifdef __linux__
    int handle = (int)syscall(SYS_pidfd_open, (pid_t)pid, 0);
    if (handle < 0 && errno == ESRCH) return 0;
#endif
    int32_t answer = 0;
    if (read_task((pid_t)pid, &t) && t.start == start && !t.zombie) {
        if ((uint64_t)t.uid != uid) answer = -1;
#ifdef __linux__
        else if (handle >= 0) answer = !syscall(SYS_pidfd_send_signal, handle, signal_number, NULL, 0) ? 1 : errno == ESRCH ? 0 : -1;
#endif
        else answer = !kill((pid_t)pid, signal_number) ? 1 : errno == ESRCH ? 0 : -1;
    }
#ifdef __linux__
    if (handle >= 0) close(handle);
#endif
    return answer;
}

/* ---- Turn limits ---- */

int dev_limits_enter(const char *stem);
int dev_limits_take(char *out, size_t cap);
void dev_users_thread(void);

#ifdef __linux__
#define BUSCTL "/usr/bin/busctl"

static int in_unit(const char *unit) {
    char line[PATH_MAX];
    size_t size = strlen(unit);
    FILE *file = fopen("/proc/self/cgroup", "re");
    int found = 0;
    while (file && !found && fgets(line, sizeof line, file)) {
        size_t n = strcspn(line, "\n");
        found = !strncmp(line, "0::", 3) && n > size + 3 && line[n - size - 1] == '/' && !strncmp(line + n - size, unit, size);
    }
    if (file) fclose(file);
    return found;
}

static int run_quietly(const char *const *argv) {
    int status;
    pid_t pid = fork();
    if (pid == 0) {
        int null = open("/dev/null", O_RDWR);
        if (null < 0 || dup2(null, 0) < 0 || dup2(null, 1) < 0) _exit(126);
        alarm(10);
        execve(argv[0], (char *const *)argv, environ);
        _exit(127);
    }
    return pid > 0 && wait_for(pid, &status, 0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0;
}

/* Asks the user's systemd for a scope that holds this process, with a memory
 * ceiling and, unless it is "0", a CPU quota. The scope ends with the runner's
 * unit. With `own` that end is at once: else what ignores a polite one would
 * outlive a killed runner by 90 seconds. A scope in a slice is a job's or a
 * turn's of a runner without users, and has 5 seconds. systemd moves the process shortly
 * after it answers, so this waits: anything started before the move would stay
 * outside. */
static int enter_scope(const char *busctl, const char *memory, const char *cpu, const char *runner,
                       const char *bus, const char *slice, const char *unit, int own) {
    char address[512], pid[24];
    int size = snprintf(address, sizeof address, "--address=%s", bus);
    if (size <= 0 || (size_t)size >= sizeof address) return 0;
    snprintf(pid, sizeof pid, "%d", (int)getpid());
    int quota = strcmp(cpu, "0") != 0;
    char count[2] = {(char)('6' + quota + 2 * (slice != NULL) + own), 0};
    const char *argv[48] = {busctl, address, "--timeout=5", "call", "org.freedesktop.systemd1",
        "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager", "StartTransientUnit",
        "ssa(sv)a(sa(sv))", unit, "fail", count,
        "PIDs", "au", "1", pid, "MemoryMax", "t", memory, "MemorySwapMax", "t", "0", "OOMPolicy", "s", "stop",
        "BindsTo", "as", "1", runner, "Description", "s", "Tico turn"};
    int n = 0;
    while (argv[n]) ++n;
    if (quota) { argv[n++] = "CPUQuotaPerSecUSec"; argv[n++] = "t"; argv[n++] = cpu; }
    if (slice) { argv[n++] = "Slice"; argv[n++] = "s"; argv[n++] = slice; argv[n++] = "TimeoutStopUSec"; argv[n++] = "t"; argv[n++] = "5000000"; }
    if (own) { argv[n++] = "KillSignal"; argv[n++] = "i"; argv[n++] = "9"; }
    argv[n] = "0";
    if (!run_quietly(argv)) return 0;
    for (int i = 0; i < 200; ++i) {
        if (in_unit(unit)) return 1;
        pause_ms(10);
    }
    return 0;
}

static int scope_stem(const char *stem) {
    if ((strncmp(stem, "tico-turn", 9) && strncmp(stem, "tico-job-", 9)) || strlen(stem) > 120) return 0;
    for (; *stem; ++stem) if (!isalnum((unsigned char)*stem) && *stem != '-') return 0;
    return 1;
}

/* What a turn may use at most, set once at the start of the runner. */
static struct { uint64_t memory; char limit[24], cpu[24], unit[256], bus[400], next[128]; } most;

static int raise_oom_score(void) {
    int score = open("/proc/self/oom_score_adj", O_WRONLY | O_CLOEXEC);
    int ok = score >= 0 && write(score, "500", 3) == 3;
    if (score >= 0) close(score);
    return ok;
}

/* In the child of a runner whose bots have users, still as root: into a scope
 * of its own. The caller becomes the bot next, or ends. */
int dev_limits_enter(const char *stem) {
    char unit[160];
    snprintf(unit, sizeof unit, "%s-%d.scope", stem, (int)getpid());
    dev_users_thread();
    return scope_stem(stem) && enter_scope(BUSCTL, most.limit, most.cpu, most.unit, most.bus, NULL, unit, 1) && raise_oom_score();
}

/* The stem of the scope that the next command enters, once. */
int dev_limits_take(char *out, size_t cap) {
    if (!*most.next || strlen(most.next) >= cap) return 0;
    strcpy(out, most.next);
    *most.next = 0;
    return 1;
}

int32_t dev_limits_next(const char *stem, size_t n) {
    *most.next = 0;
    return most.memory && text_of(most.next, sizeof most.next, stem, n) && scope_stem(most.next);
}

uint64_t dev_limits_memory(void) { return most.memory; }

/* The ceiling that holds for this process. The kernel rounds it down to a page. */
static int limited_here(void) {
    char line[PATH_MAX], path[PATH_MAX + 64];
    unsigned long long given = 0;
    FILE *file = fopen("/proc/self/cgroup", "re");
    *path = 0;
    while (file && fgets(line, sizeof line, file)) {
        line[strcspn(line, "\n")] = 0;
        if (!strncmp(line, "0::", 3)) snprintf(path, sizeof path, "/sys/fs/cgroup%s/memory.max", line + 3);
    }
    if (file) fclose(file);
    if (!*path || !(file = fopen(path, "re"))) return 0;
    int ok = fscanf(file, "%llu", &given) == 1 && given && given <= most.memory;
    fclose(file);
    return ok;
}

/* Remembers the limits. With `own`, turns enter their scope as root before
 * they become their bot, and one real child tries that here. 1 is ready. */
int32_t dev_limits_open(uint64_t memory, uint64_t cpu, const char *unit, size_t un, const char *bus, size_t bn, int32_t own) {
    int status;
    memset(&most, 0, sizeof most);
    if (!memory || !text_of(most.unit, sizeof most.unit, unit, un) || !text_of(most.bus, sizeof most.bus, bus, bn)) return 0;
    snprintf(most.limit, sizeof most.limit, "%llu", (unsigned long long)memory);
    snprintf(most.cpu, sizeof most.cpu, "%llu", (unsigned long long)cpu);
    most.memory = memory;
    if (!own) return 1;
    pid_t pid = fork();
    if (pid == 0) _exit(dev_limits_enter("tico-turn-probe") && limited_here() ? 0 : 1);
    if (pid > 0 && wait_for(pid, &status, 0) == pid && WIFEXITED(status) && !WEXITSTATUS(status)) return 1;
    most.memory = 0;
    return 0;
}

/* What systemd says to one call, at most cap - 1 bytes of it. */
static int ask_systemd(char *out, size_t cap, const char *path, const char *interface, const char *method,
                       const char *shape, const char *first, const char *second, const char *third) {
    char address[512];
    int pipes[2], status;
    snprintf(address, sizeof address, "--address=%s", most.bus);
    const char *argv[] = {BUSCTL, address, "--timeout=2", "call", "org.freedesktop.systemd1", path, interface, method,
        shape, first, second, third, NULL};
    if (pipe2(pipes, O_CLOEXEC)) return 0;
    pid_t pid = fork();
    if (pid == 0) {
        int null = open("/dev/null", O_RDWR);
        if (null < 0 || dup2(null, 0) < 0 || dup2(pipes[1], 1) < 0 || dup2(null, 2) < 0) _exit(126);
        alarm(3);
        execve(argv[0], (char *const *)argv, environ);
        _exit(127);
    }
    close(pipes[1]);
    size_t used = 0;
    ssize_t got;
    while (pid > 0 && used + 1 < cap && ((got = read(pipes[0], out + used, cap - 1 - used)) > 0 || (got < 0 && errno == EINTR)))
        if (got > 0) used += (size_t)got;
    out[used] = 0;
    close(pipes[0]);
    return pid > 0 && wait_for(pid, &status, 0) == pid && WIFEXITED(status) && !WEXITSTATUS(status);
}

/* A number of one file of a cgroup, such as "oom_kill" of memory.events. */
static uint64_t group_count(const char *group, const char *name, const char *key) {
    char path[PATH_MAX], line[128];
    unsigned long long count = 0;
    size_t size = strlen(key);
    snprintf(path, sizeof path, "/sys/fs/cgroup%s/%s", group, name);
    FILE *file = fopen(path, "re");
    while (file && fgets(line, sizeof line, file))
        if (!strncmp(line, key, size) && line[size] == ' ') count = strtoull(line + size, NULL, 10);
    if (file) fclose(file);
    return count;
}

static int quoted(const char *text, const char *after, char *out, size_t cap) {
    const char *from = strstr(text, after), *to = from ? strchr(from + strlen(after), '"') : NULL;
    if (!to) return 0;
    from += strlen(after);
    if ((size_t)(to - from) >= cap) return 0;
    memcpy(out, from, (size_t)(to - from));
    out[to - from] = 0;
    return 1;
}

/* 1 when the kernel ended something in the scope of this stem because the
 * scope was full. systemd hears of that a moment after the turn's end. */
int32_t dev_limits_ended(const char *stem, size_t n) {
    char wanted[160], said[8192], unit[200], path[700] = "/org/freedesktop/systemd1/unit/", result[64], group[600];
    if (!most.memory || !text_of(wanted, sizeof wanted - 8, stem, n) || !scope_stem(wanted)) return 0;
    strcat(wanted, "-*.scope");
    if (!ask_systemd(said, sizeof said, "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager", "ListUnitsByPatterns",
                     "asas", "0", "1", wanted) || !quoted(said, " \"", unit, sizeof unit)) return 0;
    size_t used = strlen(path);
    for (const char *at = unit; *at; ++at)
        used += (size_t)snprintf(path + used, sizeof path - used, isalnum((unsigned char)*at) ? "%c" : "_%02x", (unsigned char)*at);
    for (int i = 0; i < 25; ++i) {
        if (!ask_systemd(said, sizeof said, path, "org.freedesktop.DBus.Properties", "GetAll", "s",
                         "org.freedesktop.systemd1.Scope", NULL, NULL) ||
            !quoted(said, "\"Result\" s \"", result, sizeof result)) return 0;
        if (!strcmp(result, "oom-kill")) {
            ask_systemd(said, sizeof said, "/org/freedesktop/systemd1", "org.freedesktop.systemd1.Manager", "ResetFailedUnit", "s", unit, NULL, NULL);
            return 1;
        }
        if (strcmp(result, "success") || !quoted(said, "\"ControlGroup\" s \"", group, sizeof group) || !*group) return 0;
        if (group_count(group, "memory.events", "oom_kill")) return 1;
        if (group_count(group, "cgroup.events", "populated")) return 0;
        pause_ms(20);
    }
    return 0;
}
#else
int dev_limits_enter(const char *stem) { (void)stem; return 0; }
int dev_limits_take(char *out, size_t cap) { (void)out; (void)cap; return 0; }
int32_t dev_limits_next(const char *stem, size_t n) { (void)stem; (void)n; return 0; }
uint64_t dev_limits_memory(void) { return 0; }
int32_t dev_limits_open(uint64_t memory, uint64_t cpu, const char *unit, size_t un, const char *bus, size_t bn, int32_t own) {
    (void)memory; (void)cpu; (void)unit; (void)un; (void)bus; (void)bn; (void)own;
    return 0;
}
int32_t dev_limits_ended(const char *stem, size_t n) { (void)stem; (void)n; return 0; }
#endif

/* The first process of a turn: enters the turn's scope, then becomes the
 * provider, which keeps its number, group and pipes. The words are busctl,
 * memory, CPU microseconds per second, the runner's unit, the bus address, an
 * optional slice, "--" and the command. Without its scope the turn still runs.
 * Returns only when the command cannot start. */
int32_t dev_turn_scope(const char *args, size_t n) {
#ifdef __linux__
    char *text = n ? copy_bytes(args, n) : NULL;
    char **words = text ? split_nul(text, n, 1024) : NULL;
    int count = 0, dashes = -1;
    while (words && words[count]) {
        if (dashes < 0 && !strcmp(words[count], "--")) dashes = count;
        ++count;
    }
    if ((dashes != 5 && dashes != 6) || dashes + 1 >= count) return 2;
    const char *given = getenv("TICO_TURN_SCOPE");
    char unit[160];
    snprintf(unit, sizeof unit, "%s-%d.scope", given && scope_stem(given) ? given : "tico-turn", (int)getpid());
    unsetenv("TICO_TURN_SCOPE");
    if (words[0][0] != '/' || !enter_scope(words[0], words[1], words[2], words[3], words[4], dashes == 6 ? words[5] : NULL, unit, 0))
        dprintf(2, "tico-runner: this turn runs without its limits (%s)\n", unit);
    /* The kernel ends a turn before the runner when memory runs out. */
    if (!raise_oom_score()) dprintf(2, "tico-runner: the turn's memory priority was not set\n");
    execve(words[dashes + 1], words + dashes + 1, environ);
    dprintf(2, "tico-runner: cannot start %s\n", words[dashes + 1]);
    return 127;
#else
    (void)args; (void)n;
    return 2;
#endif
}

#ifdef __linux__
/* The first line of a small file of the kernel, without its end. */
static int first_line(const char *folder, const char *name, char *out, size_t cap) {
    char path[PATH_MAX + 64];
    snprintf(path, sizeof path, "%s/%s", folder, name);
    FILE *file = fopen(path, "re");
    int ok = file && fgets(out, (int)cap, file);
    if (file) fclose(file);
    if (ok) out[strcspn(out, "\n")] = 0;
    return ok;
}

/* 1 when this process is in that scope right under that slice, and the slice
 * still has a ceiling for memory and processes. Whoever runs as this user can
 * change a slice while the runner goes on. */
static int in_slice(const char *slice, const char *unit) {
    char line[PATH_MAX], folder[PATH_MAX + 32] = "", end[400], said[64];
    FILE *file = fopen("/proc/self/cgroup", "re");
    snprintf(end, sizeof end, "/%s/%s", slice, unit);
    while (file && fgets(line, sizeof line, file)) {
        line[strcspn(line, "\n")] = 0;
        size_t size = strlen(line), tail = strlen(end);
        if (strncmp(line, "0::/", 4) || size < tail + 3 || strcmp(line + size - tail, end)) continue;
        line[size - strlen(unit) - 1] = 0;
        snprintf(folder, sizeof folder, "/sys/fs/cgroup%s", line + 3);
    }
    if (file) fclose(file);
    return *folder && first_line(folder, "memory.max", said, sizeof said) && isdigit((unsigned char)*said) &&
        first_line(folder, "pids.max", said, sizeof said) && isdigit((unsigned char)*said) &&
        first_line(folder, "memory.swap.max", said, sizeof said) && !strcmp(said, "0");
}
#endif

/* The first process of a job where the bots have no users. The words are
 * "must" or "may", busctl, memory, the runner's unit, the bus address, the
 * slice, the start of the scope's name, "--" and the command. A job that must
 * have its limits does not start without them: 125, and why on its output. */
int32_t dev_job_scope(const char *args, size_t n) {
#ifdef __linux__
    char *text = n ? copy_bytes(args, n) : NULL;
    char **words = text ? split_nul(text, n, 1024) : NULL;
    int count = 0;
    char unit[160];
    while (words && words[count]) ++count;
    if (count < 9 || strcmp(words[7], "--") || !scope_stem(words[6]) || words[1][0] != '/') return 2;
    snprintf(unit, sizeof unit, "%s-%d.scope", words[6], (int)getpid());
    int kept = enter_scope(words[1], words[2], "0", words[3], words[4], words[5], unit, 0) && in_slice(words[5], unit);
    if (!kept && !strcmp(words[0], "must")) {
        dprintf(1, "tico-runner: this job was not kept to its limits\n");
        return 125;
    }
    execve(words[8], words + 8, environ);
    dprintf(2, "tico-runner: cannot start %s\n", words[8]);
    return 127;
#else
    (void)args; (void)n;
    return 2;
#endif
}

/* 1 when something takes a connection at this socket, or at this port of the
 * computer itself. One that is too busy to take it is there too. */
int32_t dev_answers(const char *place, size_t n) {
    char text[sizeof((struct sockaddr_un *)0)->sun_path];
    struct sockaddr_un local = {.sun_family = AF_UNIX};
    struct sockaddr_in near = {.sin_family = AF_INET};
    if (!text_of(text, sizeof text, place, n)) return 0;
    int port = *text == '/' ? 0 : atoi(text);
    int fd = socket(port ? AF_INET : AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return 0;
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    fcntl(fd, F_SETFL, O_NONBLOCK);
    memcpy(local.sun_path, text, strlen(text) + 1);
    near.sin_port = htons((uint16_t)port);
    near.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    int found = !connect(fd, port ? (struct sockaddr *)&near : (struct sockaddr *)&local, port ? sizeof near : sizeof local);
    if (!found && errno == EAGAIN) found = 1;
    if (!found && errno == EINPROGRESS) {
        struct pollfd wait = {.fd = fd, .events = POLLOUT};
        int problem = 1;
        socklen_t size = sizeof problem;
        found = poll(&wait, 1, 2000) == 1 && !getsockopt(fd, SOL_SOCKET, SO_ERROR, &problem, &size) && !problem;
    }
    close(fd);
    return found;
}

/* Whose this folder is, or -1 when it is none. A link is none. */
int64_t dev_folder_owner(const char *path, size_t n) {
    char text[PATH_MAX];
    struct stat s;
    return text_of(text, sizeof text, path, n) && !lstat(text, &s) && S_ISDIR(s.st_mode) ? (int64_t)s.st_uid : -1;
}

void dev_isolation_pause(uint64_t ms) { pause_ms(ms > 5000 ? 5000 : ms); }

/* ---- Credentials ---- */

/* Reads one variable a turn's credential helper needs. No other name. */
uint64_t dev_credential_setting(const char *name, size_t n, char *out, size_t cap) {
    static const char *const known[] = {"HUB_TOKEN", "GH_TOKEN", "GH_REPO", "TICO_CRED_SOCKET", "TICO_GITHUB_TOKENS",
        "TICO_GITHUB_OTHER_TOKEN", "TICO_GITHUB_REPOSITORY", "TICO_GITHUB_HOST", "TICO_GITHUB_GH",
        /* For the computer's own Git sign-in, where a company gives no token. */
        "PATH", "HOME", "USER", "LOGNAME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS"};
    char key[64];
    if (!text_of(key, sizeof key, name, n)) return REFUSED;
    for (size_t i = 0; i < sizeof known / sizeof *known; ++i) {
        if (strcmp(key, known[i])) continue;
        const char *value = getenv(key);
        size_t size = value ? strlen(value) : 0;
        if (!value || size > cap) return REFUSED;
        memcpy(out, value, size);
        return size;
    }
    return REFUSED;
}

static int socket_address(struct sockaddr_un *address, const char *path, size_t n) {
    memset(address, 0, sizeof *address);
    address->sun_family = AF_UNIX;
    return text_of(address->sun_path, sizeof address->sun_path, path, n);
}

static int quiet_socket(int fd) {
    if (fd < 0) return -1;
    fcntl(fd, F_SETFD, FD_CLOEXEC);
    fcntl(fd, F_SETFL, O_NONBLOCK);
#ifdef SO_NOSIGPIPE
    int on = 1;
    setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &on, sizeof on);
#endif
    return fd;
}

static int ready(int fd, short event, uint64_t deadline) {
    for (;;) {
        uint64_t now = now_ms();
        if (now >= deadline) return 0;
        struct pollfd wait = {fd, event, 0};
        int n = poll(&wait, 1, (int)(deadline - now));
        if (n > 0) return 1;
        if (n == 0 || errno != EINTR) return 0;
    }
}

static int send_line(int fd, const char *text, size_t n, uint64_t deadline) {
    int flags = 0;
#ifdef MSG_NOSIGNAL
    flags = MSG_NOSIGNAL;
#endif
    char line[4097];
    if (n >= sizeof line || memchr(text, '\n', n)) return 0;
    memcpy(line, text, n);
    line[n++] = '\n';
    for (size_t sent = 0; sent < n;) {
        ssize_t got = send(fd, line + sent, n - sent, flags);
        if (got > 0) { sent += (size_t)got; continue; }
        if (got < 0 && errno == EINTR) continue;
        if (got < 0 && errno != EAGAIN && errno != EWOULDBLOCK) return 0;
        if (!ready(fd, POLLOUT, deadline)) return 0;
    }
    return 1;
}

static uint64_t read_line(int fd, char *out, size_t cap, uint64_t deadline) {
    size_t used = 0;
    if (cap > 4096) cap = 4096;
    while (used < cap) {
        ssize_t got = recv(fd, out + used, cap - used, 0);
        if (got > 0) {
            char *end = memchr(out + used, '\n', (size_t)got);
            if (end) return (uint64_t)(end - out);
            used += (size_t)got;
            continue;
        }
        if (got == 0) return REFUSED;
        if (errno == EINTR) continue;
        if ((errno != EAGAIN && errno != EWOULDBLOCK) || !ready(fd, POLLIN, deadline)) return REFUSED;
    }
    return REFUSED;
}

/* One question and one answer, a line each. */
uint64_t dev_credential_ask(const char *path, size_t pn, const char *line, size_t n, uint64_t timeout,
                            char *out, size_t cap) {
    struct sockaddr_un address;
    if (!socket_address(&address, path, pn) || timeout > 60000) return REFUSED;
    int fd = quiet_socket(socket(AF_UNIX, SOCK_STREAM, 0));
    uint64_t deadline = now_ms() + timeout, answer = REFUSED;
    if (fd < 0) return REFUSED;
    int joined = !connect(fd, (struct sockaddr *)&address, sizeof address);
    /* Linux answers EAGAIN while the queue of the desk is full, and poll()
     * cannot wait for that. */
    while (!joined && errno == EAGAIN && now_ms() < deadline) {
        pause_ms(20);
        joined = !connect(fd, (struct sockaddr *)&address, sizeof address);
    }
    if (!joined && errno == EINPROGRESS && ready(fd, POLLOUT, deadline)) {
        int problem = 1;
        socklen_t size = sizeof problem;
        joined = !getsockopt(fd, SOL_SOCKET, SO_ERROR, &problem, &size) && !problem;
    }
    if (joined && send_line(fd, line, n, deadline)) answer = read_line(fd, out, cap, deadline);
    close(fd);
    return answer;
}

/* Listens at a private path. Only a leftover socket of ours is replaced. */
int32_t dev_credential_listen(const char *path, size_t n, uint64_t uid, uint64_t gid) {
    struct sockaddr_un address;
    struct stat old;
    if (!socket_address(&address, path, n) || uid >= UINT32_MAX || gid >= UINT32_MAX) return -1;
    if (!lstat(address.sun_path, &old)) {
        if (!S_ISSOCK(old.st_mode) || (old.st_uid != geteuid() && geteuid()) || unlink(address.sun_path)) return -1;
    } else if (errno != ENOENT) return -1;
    int fd = quiet_socket(socket(AF_UNIX, SOCK_STREAM, 0));
    if (fd < 0) return -1;
    mode_t before = umask(0177);
    int bound = !bind(fd, (struct sockaddr *)&address, sizeof address);
    umask(before);
    if (bound && (!uid || geteuid() || !lchown(address.sun_path, (uid_t)uid, (gid_t)gid)) && !listen(fd, 16)) return fd;
    if (bound) (void)unlink(address.sun_path);
    close(fd);
    return -1;
}

static uid_t peer_of(int fd) {
    uid_t peer = (uid_t)-1;
#ifdef __linux__
    struct ucred who;
    socklen_t size = sizeof who;
    if (!getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &who, &size)) peer = who.uid;
#else
    gid_t group;
    if (getpeereid(fd, &peer, &group)) peer = (uid_t)-1;
#endif
    return peer;
}

/* This user, root or the bot user. */
static int own_peer(int fd, uint64_t uid) {
    uid_t peer = peer_of(fd);
    return peer == geteuid() || peer == 0 || (uid && (uint64_t)peer == uid);
}

/* Waits for one question. Returns connection << 32 | length, 0 on timeout.
 * Anyone but this user, root or the bot user is hung up on. */
uint64_t dev_credential_next(int32_t server, uint64_t uid, uint64_t timeout, char *out, size_t cap) {
    if (server < 0 || timeout > 60000) return REFUSED;
    uint64_t deadline = now_ms() + timeout;
    while (ready(server, POLLIN, deadline)) {
        int fd = quiet_socket(accept(server, NULL, NULL));
        if (fd < 0) continue;
        int known = own_peer(fd, uid);
        /* A silent client may not keep the next one waiting for long. */
        uint64_t brief = now_ms() + 2000;
        uint64_t length = known ? read_line(fd, out, cap, brief < deadline ? brief : deadline) : REFUSED;
        if (length != REFUSED) return (uint64_t)fd << 32 | length;
        close(fd);
    }
    return 0;
}

int32_t dev_credential_reply(uint64_t connection, const char *line, size_t n) {
    if (connection < 3 || connection > INT32_MAX) return 0;
    int sent = send_line((int)connection, line, n, now_ms() + 2000);
    close((int)connection);
    return sent;
}

void dev_credential_close(int32_t server, const char *path, size_t n) {
    struct sockaddr_un address;
    struct stat info;
    if (server >= 0) close(server);
    if (socket_address(&address, path, n) && !lstat(address.sun_path, &info) && S_ISSOCK(info.st_mode))
        (void)unlink(address.sun_path);
}

/* A turn's bearer, through the descriptor it inherited. Darwin shares one
 * offset between every opening of it, so each read names its position. */
uint64_t dev_credential_lease(const char *path, size_t n, char *out, size_t cap) {
    char name[PATH_MAX];
    struct stat info;
    if (!text_of(name, sizeof name, path, n)) return REFUSED;
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return REFUSED;
    ssize_t got = fstat(fd, &info) || !S_ISREG(info.st_mode) ? -1 : pread(fd, out, cap, 0);
    close(fd);
    return got < 0 ? REFUSED : (uint64_t)got;
}

/* The run loop's credential desk. It serves the same protocol as
 * dev_credential_next, for many clients at once and without ever waiting: a
 * question may stay open while its token is fetched. Its folder has a short
 * fixed name, because a socket path has little room. */
enum { DESK_SEATS = 64, DESK_GUEST = 16, DESK_LINE = 4096, DESK_WAIT = 20000 };
static struct { int fd, asked; uid_t peer; uint64_t id, until; size_t used, whole; char line[DESK_LINE]; } seats[DESK_SEATS];
static struct { int server; char socket[100], tools[100], gh[110]; } desk = {.server = -1};
static uint64_t desk_serial;

static void leave_seat(int i) {
    if (seats[i].id) close(seats[i].fd);
    memset(&seats[i], 0, sizeof seats[i]);
}

static int desk_whole(const char *program) {
    char target[PATH_MAX];
    struct stat info;
    ssize_t n = readlink(desk.gh, target, sizeof target);
    return desk.server >= 0 && !lstat(desk.socket, &info) && S_ISSOCK(info.st_mode) &&
        n == (ssize_t)strlen(program) && !memcmp(target, program, (size_t)n);
}

/* Opens the desk for one registration, or repairs one a cleaner of temporary
 * files damaged. Writes the folder's name and returns its length, or 0. */
uint64_t dev_desk_open(const char *key, size_t kn, const char *program, size_t pn, char *out, size_t cap) {
    char folder[80], self[PATH_MAX], name[33];
    if (!kn || kn > 32 || !text_of(name, sizeof name, key, kn) || strspn(name, "0123456789abcdef") != kn ||
        !text_of(self, sizeof self, program, pn) || *self != '/') return 0;
    /* In /tmp a bot could take the name first, while no runner has it, and no
     * bot would get a token any more. */
    const char *place = dev_users_on() ? "/run" : "/tmp";
    int size = snprintf(folder, sizeof folder, "%s/tico-cred-%lu-%s", place, (unsigned long)geteuid(), name);
    if (size <= 0 || (size_t)size >= sizeof folder || (size_t)size > cap) return 0;
    snprintf(desk.socket, sizeof desk.socket, "%s/git.sock", folder);
    snprintf(desk.tools, sizeof desk.tools, "%s/bin", folder);
    snprintf(desk.gh, sizeof desk.gh, "%s/gh", desk.tools);
    if (!desk_whole(self)) {
        int root = open(place, O_DIRECTORY | O_CLOEXEC | O_RDONLY);
        int home = root < 0 ? -1 : private_dir(root, folder + 5);
        int tools = home < 0 ? -1 : private_dir(home, "bin");
        struct stat old;
        int ok = tools >= 0;
        if (ok && !fstatat(tools, "gh", &old, AT_SYMLINK_NOFOLLOW))
            ok = S_ISLNK(old.st_mode) && !unlinkat(tools, "gh", 0);
        ok = ok && !symlinkat(self, tools, "gh");
        if (ok) {
            if (desk.server >= 0) close(desk.server);
            desk.server = dev_credential_listen(desk.socket, strlen(desk.socket), 0, 0);
            ok = desk.server >= 0;
            /* Any bot may knock. Who it is decides what it can ask for. */
            if (ok && dev_users_on()) ok = !fchmod(home, 0711) && !fchmod(tools, 0711) && !fchmodat(home, "git.sock", 0666, 0);
        }
        if (tools >= 0) close(tools);
        if (home >= 0) close(home);
        if (root >= 0) close(root);
        if (!ok) return 0;
    }
    memcpy(out, folder, (size_t)size);
    return (uint64_t)size;
}

/* Takes in what the client sent so far. */
static void hear_seat(int i) {
    size_t used = seats[i].used;
    ssize_t got = recv(seats[i].fd, seats[i].line + used, DESK_LINE - used, 0);
    if (got < 0 && (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK)) return;
    if (got <= 0) { leave_seat(i); return; }
    char *end = memchr(seats[i].line + used, '\n', (size_t)got);
    seats[i].used = used + (size_t)got;
    if (end) seats[i].whole = (size_t)(end - seats[i].line);
    if (end ? !seats[i].whole : seats[i].used == DESK_LINE) leave_seat(i);
}

/* Agents can share a user, so a user with too many clients that asked nothing
 * yet loses the one that waited longest, and never the newest. A client that
 * asks at once is heard at once, whatever another agent of that user does. */
static void thin_seats(uid_t peer) {
    int same = 0, oldest = -1;
    for (int j = 0; j < DESK_SEATS; ++j) {
        if (!seats[j].id || seats[j].peer != peer || seats[j].asked || seats[j].whole) continue;
        ++same;
        if (oldest < 0 || seats[j].id < seats[oldest].id) oldest = j;
    }
    if (same > DESK_GUEST) leave_seat(oldest);
}

/* The next whole question as id << 16 | length, or 0 when none is ready. */
uint64_t dev_desk_next(char *out, size_t cap) {
    if (desk.server < 0) return 0;
    uint64_t now = now_ms();
    for (int i = 0; i < DESK_SEATS; ++i) {
        if (seats[i].id && now >= seats[i].until) leave_seat(i);
        if (seats[i].id) continue;
        int fd = quiet_socket(accept(desk.server, NULL, NULL));
        if (fd < 0) break;
        uid_t peer = peer_of(fd);
        if (peer != geteuid() && peer && !dev_users_foreign(peer)) { close(fd); continue; }
        seats[i].peer = peer;
        seats[i].fd = fd;
        seats[i].id = ++desk_serial * DESK_SEATS + (uint64_t)i;
        seats[i].until = now + 2000;
        hear_seat(i);
        if (peer != geteuid() && peer) thin_seats(peer);
    }
    for (int i = 0; i < DESK_SEATS; ++i) {
        if (!seats[i].id || seats[i].asked) continue;
        if (!seats[i].whole) hear_seat(i);
        size_t length = seats[i].whole;
        if (!seats[i].id || !length) continue;
        if (length > cap) { leave_seat(i); continue; }
        memcpy(out, seats[i].line, length);
        memset(seats[i].line, 0, DESK_LINE);
        seats[i].asked = 1;
        seats[i].until = now + DESK_WAIT;
        return seats[i].id << 16 | length;
    }
    return 0;
}

/* Who asked it. */
uint64_t dev_desk_peer(uint64_t id) {
    int i = (int)(id % DESK_SEATS);
    return id && seats[i].id == id ? seats[i].peer : REFUSED;
}

/* Answers and hangs up. An id whose client already left is not an error to
 * act on. The kernel holds a whole answer, so this never waits. */
int32_t dev_desk_answer(uint64_t id, const char *line, size_t n) {
    int i = (int)(id % DESK_SEATS);
    if (!id || seats[i].id != id) return 0;
    int sent = send_line(seats[i].fd, line, n, now_ms());
    leave_seat(i);
    return sent;
}

void dev_desk_close(void) {
    if (desk.server < 0) return;
    for (int i = 0; i < DESK_SEATS; ++i) leave_seat(i);
    dev_credential_close(desk.server, desk.socket, strlen(desk.socket));
    desk.server = -1;
    (void)unlink(desk.gh);
    (void)rmdir(desk.tools);
    desk.socket[strlen(desk.socket) - strlen("/git.sock")] = 0;
    (void)rmdir(desk.socket);
}

static int dropped_setting(const char *entry) {
    static const char *const first[] = {"GH_TOKEN=", "GITHUB_TOKEN=", "GH_ENTERPRISE_TOKEN=", "GITHUB_ENTERPRISE_TOKEN=",
        "TICO_GITHUB_", "TICO_CRED_SOCKET=", "HUB_TOKEN="};
    for (size_t i = 0; i < sizeof first / sizeof *first; ++i)
        if (!strncmp(entry, first[i], strlen(first[i]))) return 1;
    return 0;
}

/* Becomes the real gh with one repository's token, or with none so that gh
 * uses its own sign-in. Returns only on failure:
 * 1 not usable, 2 it is this program again, 3 it could not start. */
int32_t dev_gh_exec(const char *program, size_t pn, const char *args, size_t an, const char *token, size_t tn) {
    char name[PATH_MAX], gh[4200], hub[4200];
    struct stat target, self;
    if (!text_of(name, sizeof name, program, pn) || *name != '/' || tn > 4096 || (tn && memchr(token, 0, tn)) ||
        an > 1048576 || stat(name, &target) || !S_ISREG(target.st_mode) || access(name, X_OK)) return 1;
#ifdef __linux__
    if (!stat("/proc/self/exe", &self) && self.st_ino == target.st_ino && self.st_dev == target.st_dev) return 2;
#else
    (void)self;
#endif
    const char *leaf = strrchr(name, '/') + 1;
    if (!strcmp(leaf, "tico-runner") || !strcmp(leaf, "runner")) return 2;
    char *text = copy_bytes(args, an);
    char **rest = text ? split_nul(text, an, 4096) : NULL;
    size_t count = 0, kept = 0, given = 0;
    while (environ[count]) ++count;
    while (rest && rest[given]) ++given;
    char **env = calloc(count + 3, sizeof *env), **argv = calloc(given + 2, sizeof *argv);
    if (!rest || !env || !argv) return 3;
    for (size_t i = 0; i < count; ++i) if (!dropped_setting(environ[i])) env[kept++] = environ[i];
    snprintf(gh, sizeof gh, "GH_TOKEN=%.*s", (int)tn, token);
    snprintf(hub, sizeof hub, "GITHUB_TOKEN=%.*s", (int)tn, token);
    if (tn) {
        env[kept++] = gh;
        env[kept] = hub;
    }
    argv[0] = name;
    memcpy(argv + 1, rest, given * sizeof *argv);
    execve(name, argv, env);
    return 3;
}
