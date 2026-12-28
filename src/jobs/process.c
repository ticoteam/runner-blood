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

/* Spawn in a private HOME. Only these fixed operations are available.
 * 1 success, 2 failure, 3 long-running, 4 print environment, 5 long log, 6 copy. */
int32_t dev_job_start(const char *folder, size_t n, int32_t mode, uint64_t memory) {
    if (n == 0 || n > 120 || memchr(folder, 0, n) || mode < 1 || mode > 6) return 0;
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
        int input = open("/dev/null", O_RDONLY);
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
        char **argv = mode == 2 ? fail : mode == 3 ? hold : mode == 4 ? inspect : mode == 5 ? tail :
                      mode == 6 ? copy : args;
        execve(argv[0], argv, env);
        _exit(127);
    }
    if (pid <= 0) return 0;
    (void)setpgid(pid, pid);
    return (int32_t)pid;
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
