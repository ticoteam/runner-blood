/* These checks act only on a private slot or a child created in this call.
 * No process ID, OS identity or arbitrary path is supplied by a fixture. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#ifdef __linux__
#include <sys/prctl.h>
#endif

static int private_dir(int parent, const char *name) {
    if (mkdirat(parent, name, 0700) && errno != EEXIST) return -1;
    int fd = openat(parent, name, O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW | O_RDONLY);
    if (fd < 0) return -1;
    struct stat info;
    if (fstat(fd, &info) || info.st_uid != geteuid() || (info.st_mode & 0777) != 0700) {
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
            if (setpgid(0, 0)) _exit(1);
            for (;;) pause();
        }
        if (ids[i] < 0 || setpgid(ids[i], ids[i])) goto finish;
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
