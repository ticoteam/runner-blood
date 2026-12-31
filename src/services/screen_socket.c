/* Linux display locks and peer-checked Unix streams. A socket belongs to
 * the x11vnc process we started, not just to the same user or path. */
#ifdef __linux__
#define _GNU_SOURCE
#endif
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#ifdef __linux__
static int local_connect(const char *name) {
    struct sockaddr_un addr = {.sun_family = AF_UNIX};
    if (strlen(name) >= sizeof addr.sun_path) return -1;
    strcpy(addr.sun_path, name);
    int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (fd < 0) return -1;
    if (connect(fd, (struct sockaddr *)&addr, sizeof addr) == 0) return fd;
    int e = errno;
    close(fd);
    errno = e;
    return -1;
}
#endif

/* With expected=0 return a holder's pid, -1 for an anonymous listener,
 * or zero for free. Otherwise return 1 only for our own live display. */
int64_t dev_display_owner(uint64_t number, int64_t expected) {
#ifdef __linux__
    if (number > 99999) return -1;
    char lock[64], path[64], text[48] = {0};
    snprintf(lock, sizeof lock, "/tmp/.X%u-lock", (unsigned)number);
    snprintf(path, sizeof path, "/tmp/.X11-unix/X%u", (unsigned)number);
    int fd = open(lock, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    struct stat st;
    long pid = 0;
    if (fd >= 0) {
        if (!fstat(fd, &st) && S_ISREG(st.st_mode)) {
            ssize_t n = read(fd, text, sizeof text - 1);
            char *tail = NULL;
            long v = strtol(text, &tail, 10);
            if (n > 0 && n < (ssize_t)sizeof text - 1 && v > 0 && v <= INT_MAX &&
                tail + strspn(tail, " \n\t\r") == text + n) pid = v;
        }
        close(fd);
    }
    if (expected) return pid == expected && !lstat(path, &st) && S_ISSOCK(st.st_mode);
    if (pid && (!kill((pid_t)pid, 0) || errno == EPERM)) return pid;
    fd = local_connect(path);
    if (fd < 0) return errno == ENOENT || errno == ECONNREFUSED ? 0 : -1;
    close(fd);
    return -1;
#else
    (void)number; (void)expected;
    return -1;
#endif
}

int32_t dev_screen_connect(const char *path, size_t n, int64_t expected) {
#ifdef __linux__
    struct sockaddr_un addr = {0};
    if (!n || n >= sizeof addr.sun_path || memchr(path, 0, n) || expected <= 1) return -1;
    memcpy(addr.sun_path, path, n);
    int fd = local_connect(addr.sun_path);
    if (fd < 0) return -1;
    struct ucred who;
    socklen_t size = sizeof who;
    if (!getsockopt(fd, SOL_SOCKET, SO_PEERCRED, &who, &size) && size == sizeof who &&
        who.pid == expected && who.uid == geteuid()) return fd;
    close(fd);
#else
    (void)path; (void)n; (void)expected;
#endif
    return -1;
}

static int32_t screen_progress(ssize_t n) {
    if (n > 0) return (int32_t)n;
    return n < 0 && (errno == EAGAIN || errno == EINTR || errno == EWOULDBLOCK) ? 0 : -1;
}
int32_t dev_screen_read(int32_t fd, uint8_t *buf, size_t cap) {
    return screen_progress(recv(fd, buf, cap, 0));
}
int32_t dev_screen_write(int32_t fd, const uint8_t *buf, size_t len) {
    return screen_progress(send(fd, buf, len, MSG_NOSIGNAL));
}
void dev_screen_close(int32_t fd) { if (fd >= 0) close(fd); }

/* Pin each private folder between uses. The startup sweep (including
 * an older Rust process's sweep) recognizes open descriptors. */
int32_t dev_screen_hold(const char *path, size_t n) {
    char name[PATH_MAX] = {0};
    if (!n || n >= sizeof name || memchr(path, 0, n)) return -1;
    memcpy(name, path, n);
    return open(name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_DIRECTORY);
}
int32_t dev_screen_ready(const char *path, size_t n) {
    char name[PATH_MAX] = {0};
    if (!n || n >= sizeof name || memchr(path, 0, n)) return 0;
    memcpy(name, path, n);
    struct stat st;
    return !lstat(name, &st) && S_ISSOCK(st.st_mode) && st.st_uid == geteuid();
}
