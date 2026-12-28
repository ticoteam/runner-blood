/* POSIX plumbing for fixed synthetic workloads. The caller never supplies
 * executable text, an argv vector, an environment or a PID from disk. */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#ifdef __APPLE__
#include <sys/event.h>
#endif
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <sys/prctl.h>
#endif

static void fixture_line(const char *text) {
    size_t size = strlen(text);
    if (write(1, text, size) != (ssize_t)size || write(1, "\n", 1) != 1) _exit(125);
}

/* Never increase an inherited limit. Check the effective value before a
 * workload can start, reporting only a numeric setup stage on failure. */
static int limit_child(int resource, rlim_t ceiling) {
    struct rlimit inherited, actual;
    if (getrlimit(resource, &inherited)) return 0;
    if (inherited.rlim_cur < ceiling) ceiling = inherited.rlim_cur;
    struct rlimit requested = {ceiling, ceiling};
    return !setrlimit(resource, &requested) && !getrlimit(resource, &actual) &&
        actual.rlim_cur == ceiling && actual.rlim_max == ceiling;
}

/* A fixed, three-level workload. Every process owns a separate lock.
 * Only the final worker can announce readiness, after its ancestors have
 * acquired theirs. No process identity is published to disk or the hub. */
static void fixture_family(int ready) {
    const char *locks[] = {"../tmp/leader.lock", "../tmp/child.lock", "../tmp/grandchild.lock"};
    const char *messages[] = {"leader ready", "child ready", "grandchild ready"};
    pid_t leader = getpid();
    for (int depth = 0; depth < 3; ++depth) {
        if (getpgrp() != leader || getsid(0) != leader) _exit(125);
        int lock = open(locks[depth], O_CREAT | O_RDWR | O_NOFOLLOW | O_NONBLOCK, 0600);
        struct stat st;
        if (lock < 0 || fstat(lock, &st) || !S_ISREG(st.st_mode) || st.st_nlink != 1 ||
            st.st_uid != geteuid() || flock(lock, LOCK_EX | LOCK_NB)) _exit(125);
        fixture_line(messages[depth]);
        if (depth == 2) {
            if (write(ready, "1", 1) != 1) _exit(125);
            break;
        }
        pid_t child = fork();
        if (child < 0) _exit(125);
        if (child > 0) break;
        close(lock);
    }
    close(ready);
    sleep(15);
    _exit(124);
}

/* A job can leave a read-only work directory. Grant the owner access on
 * the already opened directory, never by resolving a path or a symlink.
 * Bound each sweep so a large fixture cannot delay all scheduler ticks. */
static int clear_entry(int parent, const char *name, dev_t device, unsigned depth, unsigned *left) {
    struct stat info;
    if (fstatat(parent, name, &info, AT_SYMLINK_NOFOLLOW)) return errno == ENOENT;
    if (!*left || depth > 32 || info.st_dev != device) return 0;
    --*left;
    if (!S_ISDIR(info.st_mode)) return depth && unlinkat(parent, name, 0) == 0;
    int fd = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
    if (fd < 0) return 0;
    struct stat opened;
    if (fstat(fd, &opened) || opened.st_dev != device || opened.st_ino != info.st_ino ||
        opened.st_uid != geteuid() || ((opened.st_mode & 0700) != 0700 && fchmod(fd, 0700))) {
        close(fd);
        return 0;
    }
    DIR *dir = fdopendir(fd);
    if (!dir) { close(fd); return 0; }
    int ok = 1;
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        const char *child = entry->d_name;
        if (!strcmp(child, ".") || !strcmp(child, "..")) continue;
        if (!clear_entry(fd, child, device, depth + 1, left)) { ok = 0; break; }
    }
    closedir(dir);
    return ok && unlinkat(parent, name, AT_REMOVEDIR) == 0;
}

int32_t dev_job_clear(const char *id, size_t n, int32_t checkout) {
    if (n != 36) return 0;
    char name[48];
    for (size_t i = 0; i < n; ++i) {
        int dash = i == 8 || i == 13 || i == 18 || i == 23;
        if (dash ? id[i] != '-' : !id[i] || !strchr("0123456789abcdef", id[i])) return 0;
        name[i] = id[i];
    }
    name[n] = 0;
    if (checkout) memcpy(name + n, ".checkout", sizeof ".checkout");
    int parent = open(checkout ? "compute-jobs" : "jobs", O_DIRECTORY | O_RDONLY | O_NOFOLLOW);
    if (parent < 0) return errno == ENOENT;
    struct stat info;
    unsigned left = 4096;
    int ok = !fstat(parent, &info) && info.st_uid == geteuid() &&
        clear_entry(parent, name, info.st_dev, 0, &left);
    close(parent);
    return ok;
}

/* Spawn in a private HOME. Only these fixed operations are available.
 * 1 success, 2 failure, 3 long-running, 4 print environment, 5 long log,
 * 6 copy, 7 through 10 fixed rewrite fixtures using a private stdin file,
 * 11 failed environment inspection with output, 12 numeric progress,
 * 13 finish normally after the fixture releases this job,
 * 14 synthetic summary, 15 three generations, 16 termination by signal. */
static int32_t start_work(const char *folder, size_t n, int32_t mode, uint64_t memory,
                          char *model, char *system_text) {
    if (n == 0 || n > 120 || memchr(folder, 0, n) || mode < 1 || mode > 16) return 0;
    char path[128];
    memcpy(path, folder, n);
    path[n] = 0;
    if (strncmp(path, "jobs/", 5) || !path[5] || strpbrk(path + 5, "/.")) return 0;
    pid_t parent = getpid();
    pid_t session = getsid(0);
    int ready[2];
    if (session < 0 || pipe(ready)) return 0;
    pid_t pid = fork();
    if (!pid) {
        close(ready[0]);
        if (setsid() != getpid() || getsid(0) == session) _exit(125);
#ifdef __linux__
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) _exit(125);
#else
        (void)parent;
#endif
        signal(SIGINT, SIG_DFL);
        signal(SIGTERM, SIG_DFL);
        signal(SIGPIPE, SIG_DFL);
        if (mode != 15) {
            if (write(ready[1], "1", 1) != 1) _exit(125);
            close(ready[1]);
        } else if (dup2(ready[1], 3) < 0) _exit(125);
        umask(077);
        int dir = open(path, O_DIRECTORY | O_RDONLY | O_NOFOLLOW);
        if (dir < 0 || fchdir(dir)) _exit(114);
        close(dir);
        char home[PATH_MAX + 10] = "HOME=";
        if (!getcwd(home + 5, PATH_MAX) || chdir("work")) _exit(115);
        int rewrite = mode >= 7 && mode <= 10;
        if (!rewrite && !getcwd(home + 5, PATH_MAX)) _exit(115);
        int input = open(rewrite ? "source.json" : "/dev/null", O_RDONLY | O_NOFOLLOW);
        int log = open("../tmp/output.log", O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
        if (input < 0 || log < 0 || dup2(input, 0) < 0 || dup2(log, 1) < 0 || dup2(log, 2) < 0) _exit(116);
        int first = mode == 15 ? 4 : 3;
#if defined(__linux__)
        if (close_range(first, ~0U, 0)) {
            for (int i = first; i < 4096; ++i) close(i);
        }
#else
        for (int i = first; i < 4096; ++i) close(i);
#endif
#ifdef __APPLE__
        /* As in the isolated Darwin probe, constrain CPU time and individual
         * files. No protected compute capability is offered on this host. */
        (void)memory;
        if (!limit_child(RLIMIT_FSIZE, 1048576)) _exit(118);
        if (!limit_child(RLIMIT_CPU, 25)) _exit(119);
#else
        if (memory && !limit_child(RLIMIT_AS, memory)) _exit(117);
#endif
        (void)setpriority(PRIO_PROCESS, 0, 10);
        char *env[] = {"PATH=/usr/bin:/bin", home, "LANG=C", "TMPDIR=../tmp", "OUT=../out", NULL};
        char *args[] = {"/usr/bin/printf", "fixture complete\n", NULL};
        char *hold[] = {"/bin/sleep", "3600", NULL};
        char *fail[] = {"/usr/bin/false", NULL};
        char *inspect[] = {"/usr/bin/env", NULL};
        char *tail[] = {"/usr/bin/printf", "%020000dEND\n", "1", NULL};
        char *copy[] = {"/bin/cp", "input.txt", "../out/result.txt", NULL};
        if (mode == 11) {
            /* Fixed environment probe, with no command interpreter. */
            char cwd[PATH_MAX];
            if (!getcwd(cwd, sizeof cwd)) _exit(125);
            fixture_line(cwd);
            for (char **p = env; *p; ++p) fixture_line(*p);
            int result = open("../out/result.txt", O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0600);
            if (result < 0 || write(result, "hello\n", 6) != 6 || close(result)) _exit(125);
            _exit(3);
        }
        if (mode == 12) {
            int fd = open("progress", O_RDONLY | O_NONBLOCK | O_NOFOLLOW);
            struct stat info;
            char digits[32];
            if (fd < 0 || fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_nlink != 1 ||
                info.st_size < 1 || info.st_size > (off_t)sizeof digits) _exit(125);
            ssize_t got = read(fd, digits, sizeof digits);
            if (got != info.st_size || close(fd)) _exit(125);
            for (ssize_t i = 0; i < got; ++i) {
                if (digits[i] < '0' || digits[i] > '9') _exit(125);
            }
            _exit(write(1, digits, (size_t)got) == got ? 0 : 125);
        }
        if (mode == 13) {
            if (write(1, "once\n", 5) != 5) _exit(125);
            struct timespec pause_time = {0, 10000000};
            for (int i = 0; i < 500; ++i) {
                struct stat info;
                if (!lstat("release", &info) && S_ISREG(info.st_mode)) _exit(0);
                nanosleep(&pause_time, NULL);
            }
            _exit(124);
        }
        if (mode == 14) {
            fixture_line("token=synthetic-private");
            fixture_line("12 passed");
            _exit(0);
        }
        if (mode == 15) fixture_family(3);
        if (mode == 16) {
            raise(SIGTERM);
            _exit(125);
        }
        if (rewrite) {
            char *runner = "../../../fake-rewriter";
            struct stat meta;
            if (lstat(runner, &meta) || !S_ISREG(meta.st_mode) || meta.st_nlink != 1 ||
                meta.st_uid != geteuid() || (meta.st_mode & 0022)) _exit(125);
            char *codex[] = {runner, "app-server", "--sandbox", "read-only", NULL};
            char *acp[] = {runner, "acp", NULL};
            char *claude[28] = {runner, "-p", "--output-format", "json", "--model", model};
            int slot = 6;
            if (mode == 8) { claude[slot++] = "--effort"; claude[slot++] = "low"; }
            char *options[] = {"--system-prompt", system_text, "--tools", "", "--disable-slash-commands",
                               "--setting-sources", "", "--strict-mcp-config", "--no-session-persistence",
                               "--max-turns", "1", "--settings", "{}", NULL};
            memcpy(claude + slot, options, sizeof options);
            execve(runner, mode == 10 ? acp : mode == 9 ? codex : claude, env);
            _exit(127);
        }
        char **argv = mode == 2 ? fail : mode == 3 ? hold : mode == 4 ? inspect : mode == 5 ? tail :
                      mode == 6 ? copy : args;
        execve(argv[0], argv, env);
        _exit(127);
    }
    close(ready[1]);
    if (pid <= 0) { close(ready[0]); return 0; }
    /* Do not expose the handle before the child's process group exists.
     * No later launch can race an immediate cancellation. */
    struct pollfd wait = {.fd = ready[0], .events = POLLIN};
    char byte = 0;
    int ok = poll(&wait, 1, 2000) > 0 && read(ready[0], &byte, 1) == 1 && byte == '1';
    close(ready[0]);
    if (!ok) {
        if (kill(-pid, SIGKILL)) (void)kill(pid, SIGKILL);
        while (waitpid(pid, NULL, 0) < 0 && errno == EINTR) {}
        return 0;
    }
    return (int32_t)pid;
}

int32_t dev_job_start(const char *folder, size_t n, int32_t mode, uint64_t memory) {
    if (mode > 6 && mode < 11) return 0;
    return start_work(folder, n, mode, memory, NULL, NULL);
}

int32_t dev_rewrite_start(int32_t mode, const char *model, size_t mn,
                          const char *prompt, size_t pn) {
    if (mode < 7 || mode > 10 || mn == 0 || mn > 128 || pn == 0 || pn > 65536 ||
        memchr(model, 0, mn) || memchr(prompt, 0, pn)) return 0;
    char *m = strndup(model, mn), *s = strndup(prompt, pn);
    int32_t child = m && s ? start_work("jobs/inbox", 10, mode, 268435456, m, s) : 0;
    free(m);
    free(s);
    return child;
}

/* Check child ownership before signaling. Wait before reusing this handle.
 * -1000 means still running, unavailable status is -1001. */
int32_t dev_job_poll(int32_t pid, int32_t stop) {
    if (pid <= 1) return -1001;
    int status;
    pid_t result;
    do { result = waitpid(pid, &status, WNOHANG); } while (result < 0 && errno == EINTR);
    if (result < 0) return -1001;
    if (result == 0) {
        if (!stop) return -1000;
        if (kill(-pid, SIGKILL)) (void)kill(pid, SIGKILL);
        do { result = waitpid(pid, &status, 0); } while (result < 0 && errno == EINTR);
        if (result != pid) return -1001;
    }
    return WIFEXITED(status) ? WEXITSTATUS(status) : -WTERMSIG(status);
}

void dev_job_sleep(uint64_t millis) {
    if (millis == 0) return;
    if (millis > 1000) millis = 1000;
#ifdef __APPLE__
    /* Only the scripted jobs driver sleeps here. Background timer coalescing
     * stretched its 450 five-ms ticks past the entire test deadline. Use a
     * single precise timer per tick without changing process scheduling. */
    int queue = kqueue();
    if (queue >= 0) {
        struct kevent timer, event;
        EV_SET(&timer, 1, EVFILT_TIMER, EV_ADD | EV_ONESHOT, NOTE_CRITICAL, (intptr_t)millis, NULL);
        int ready = kevent(queue, &timer, 1, NULL, 0, NULL);
        if (!ready) {
            do { ready = kevent(queue, NULL, 0, &event, 1, NULL); }
            while (ready < 0 && errno == EINTR);
        }
        close(queue);
        if (ready == 1 && !(event.flags & EV_ERROR)) return;
    }
#endif
    struct timespec delay = {millis / 1000, (millis % 1000) * 1000000};
    while (nanosleep(&delay, &delay) < 0 && errno == EINTR) {}
}
