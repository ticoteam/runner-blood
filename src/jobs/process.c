/* POSIX plumbing for fixed synthetic workloads. The caller never supplies
 * executable text, an argv vector, an environment or a PID from disk. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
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

/* Spawn in a private HOME. Only these fixed operations are available.
 * 1 success, 2 failure, 3 long-running, 4 print environment, 5 long log,
 * 6 copy, 7 through 10 fixed rewrite fixtures using a private stdin file,
 * 11 failed environment inspection with output, 12 numeric progress,
 * 13 finish normally after the fixture releases this job. */
static int32_t start_work(const char *folder, size_t n, int32_t mode, uint64_t memory,
                          char *model, char *system_text) {
    if (n == 0 || n > 120 || memchr(folder, 0, n) || mode < 1 || mode > 13) return 0;
    char path[128];
    memcpy(path, folder, n);
    path[n] = 0;
    if (strncmp(path, "jobs/", 5) || !path[5] || strpbrk(path + 5, "/.")) return 0;
    pid_t parent = getpid();
    pid_t pid = fork();
    if (!pid) {
        if (setpgid(0, 0)) _exit(125);
#ifdef __linux__
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) _exit(125);
#else
        (void)parent;
#endif
        signal(SIGINT, SIG_DFL);
        signal(SIGTERM, SIG_DFL);
        signal(SIGPIPE, SIG_DFL);
        umask(077);
        int dir = open(path, O_DIRECTORY | O_RDONLY | O_NOFOLLOW);
        if (dir < 0 || fchdir(dir)) _exit(125);
        close(dir);
        char home[PATH_MAX + 10] = "HOME=";
        if (!getcwd(home + 5, PATH_MAX) || chdir("work")) _exit(125);
        int rewrite = mode >= 7 && mode <= 10;
        if (!rewrite && !getcwd(home + 5, PATH_MAX)) _exit(125);
        int input = open(rewrite ? "source.json" : "/dev/null", O_RDONLY | O_NOFOLLOW);
        int log = open("../tmp/output.log", O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW, 0600);
        if (input < 0 || log < 0 || dup2(input, 0) < 0 || dup2(log, 1) < 0 || dup2(log, 2) < 0) _exit(125);
#if defined(__linux__)
        if (close_range(3, ~0U, 0)) {
            for (int i = 3; i < 4096; ++i) close(i);
        }
#else
        for (int i = 3; i < 4096; ++i) close(i);
#endif
        if (memory) {
            struct rlimit limit = {memory, memory};
            if (setrlimit(RLIMIT_AS, &limit)) _exit(125);
        }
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
    if (pid <= 0) return 0;
    (void)setpgid(pid, pid);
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
    if (millis > 1000) millis = 1000;
    struct timespec delay = {millis / 1000, (millis % 1000) * 1000000};
    while (nanosleep(&delay, &delay) < 0 && errno == EINTR) {}
}
