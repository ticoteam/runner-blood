/* POSIX and libcurl bindings for the development transport. No environment
 * credentials, remote hosts, redirects, PATH-based provider lookup or shell. */
#define _POSIX_C_SOURCE 200809L
#include <curl/curl.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#ifdef __linux__
#include <sys/prctl.h>
#endif

static volatile sig_atomic_t stopping;
static void stop(int sig) { (void)sig; stopping = 1; }
int32_t dev_stopping(void) { return stopping; }

static int local_file(const char *name) {
    struct stat st;
    return !lstat(name, &st) && S_ISREG(st.st_mode) && st.st_uid == getuid() && st.st_nlink == 1;
}

int32_t dev_guard(int32_t exclusive) {
    char root[PATH_MAX];
    if (!getcwd(root, sizeof root)) return 0;
    const char *prefix = "/tmp/blood-runner-";
#ifdef __APPLE__
    prefix = "/private/tmp/blood-runner-";
#endif
    struct stat st;
    if (strncmp(root, prefix, strlen(prefix)) || strchr(root + strlen(prefix), '/') ||
        stat(".", &st) || st.st_uid != getuid() || (st.st_mode & 077) ||
        !local_file(".synthetic")) return 0;
    umask(077);
    if (exclusive) {
        int fd = open(".lock", O_NOFOLLOW | O_CREAT | O_CLOEXEC | O_RDWR, 0600);
        if (fd < 0 || flock(fd, LOCK_EX | LOCK_NB)) {
            if (fd >= 0) close(fd);
            return 0;
        }
    }
    signal(SIGPIPE, SIG_IGN);
    signal(SIGTERM, stop);
    signal(SIGINT, stop);
    return 1;
}

struct sink { uint8_t *p; size_t n, cap; };
static size_t receive(void *data, size_t sz, size_t count, void *ctx) {
    struct sink *s = ctx;
    if (sz && count > (s->cap - s->n) / sz) return 0;
    memcpy(s->p + s->n, data, sz * count);
    s->n += sz * count;
    return sz * count;
}

/* The upper word is the HTTP status, lower word the response length. */
uint64_t dev_request(uint64_t port, const char *path, size_t pn,
                     const char *body, size_t bn, const char *key, size_t kn,
                     uint8_t *out, size_t cap) {
    if (port < 1024 || port > 65535 || !pn || pn > 1024 || kn > 512) return 0;
    for (size_t i = 0; i < pn; ++i) if (path[i] <= 32 || path[i] >= 127) return 0;
    for (size_t i = 0; i < kn; ++i) if (key[i] <= 32 || key[i] >= 127) return 0;
    char url[1100], header[544];
    snprintf(url, sizeof url, "http://127.0.0.1:%u/api/v2/%.*s", (unsigned)port, (int)pn, path);
    struct sink s = {out, 0, cap};
    CURL *h = curl_easy_init();
    if (!h) return 0;
    struct curl_slist *headers = curl_slist_append(NULL, "Content-Type: application/json");
    headers = curl_slist_append(headers, "Authorization: Bearer synthetic");
    if (kn) {
        snprintf(header, sizeof header, "Idempotency-Key: %.*s", (int)kn, key);
        headers = curl_slist_append(headers, header);
    }
    curl_easy_setopt(h, CURLOPT_URL, url);
    curl_easy_setopt(h, CURLOPT_PROXY, "");
    curl_easy_setopt(h, CURLOPT_NOPROXY, "*");
    curl_easy_setopt(h, CURLOPT_NOSIGNAL, 1L);
    curl_easy_setopt(h, CURLOPT_TIMEOUT_MS, 2000L);
    curl_easy_setopt(h, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(h, CURLOPT_WRITEFUNCTION, receive);
    curl_easy_setopt(h, CURLOPT_WRITEDATA, &s);
    if (bn) {
        curl_easy_setopt(h, CURLOPT_POSTFIELDSIZE_LARGE, (curl_off_t)bn);
        curl_easy_setopt(h, CURLOPT_POSTFIELDS, body);
    }
    long status = 0;
    if (!curl_easy_perform(h)) curl_easy_getinfo(h, CURLINFO_RESPONSE_CODE, &status);
    curl_slist_free_all(headers);
    curl_easy_cleanup(h);
    return ((uint64_t)status << 32) | s.n;
}

struct child {
    pid_t pid;
    int input, output;
    size_t sent, length;
    char *pending;
};

static void close_fd(int *fd) {
    if (*fd != -1) close(*fd);
    *fd = -1;
}

static int pipe_pair(int pair[2]) {
    if (pipe(pair)) return -1;
    for (int i = 0; i < 2; ++i) {
        if (fcntl(pair[i], F_SETFD, FD_CLOEXEC) < 0) {
            close(pair[0]); close(pair[1]); return -1;
        }
    }
    return 0;
}

void *dev_spawn(const char *args, size_t n) {
    if (!local_file("fake-provider") || !n || n > 131072 || memchr(args, 0, n)) return NULL;
    struct child *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    char *copy = strndup(args, n);
    if (!copy) { free(c); return NULL; }
    char *argv[256] = {"./fake-provider", copy};
    size_t argc = 2;
    for (size_t i = 0; i < n; ++i) {
        if (copy[i] == '\n') {
            if (argc >= 255) goto fail;
            copy[i] = 0;
            argv[argc++] = copy + i + 1;
        }
    }
    int in[2], out[2];
    if (pipe_pair(in)) goto fail;
    if (pipe_pair(out)) { close(in[0]); close(in[1]); goto fail; }
    if (fcntl(in[1], F_SETFL, O_NONBLOCK) == -1 || fcntl(out[0], F_SETFL, O_NONBLOCK) == -1) {
        close(in[0]); close(in[1]); close(out[0]); close(out[1]); goto fail;
    }
    pid_t parent = getpid();
    pid_t pid = fork();
    if (pid == 0) {
        if (setpgid(0, 0)) _exit(126);
#ifdef __linux__
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) _exit(126);
#endif
        signal(SIGPIPE, SIG_DFL);
        int nullfd = open("/dev/null", O_WRONLY);
        if (dup2(in[0], 0) < 0 || dup2(out[1], 1) < 0 || dup2(nullfd, 2) < 0) _exit(126);
        close(nullfd);
        char *env[] = {"PATH=/usr/bin:/bin", "HOME=.", "LANG=C.UTF-8", "TICO_SYNTHETIC=1", NULL};
        execve(argv[0], argv, env);
        _exit(127);
    }
    close(in[0]); close(out[1]);
    if (pid < 0) { close(in[1]); close(out[0]); goto fail; }
    setpgid(pid, pid);
    free(copy);
    c->pid = pid;
    c->input = in[1];
    c->output = out[0];
    return c;
fail:
    free(copy); free(c); return NULL;
}

static int flush(struct child *c) {
    while (c->sent < c->length) {
        ssize_t n = write(c->input, c->pending + c->sent, c->length - c->sent);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && errno == EAGAIN) return 0;
        if (n <= 0) return -1;
        c->sent += (size_t)n;
    }
    c->sent = c->length = 0;
    return 0;
}

int32_t dev_frame(struct child *c, const char *frame, size_t n) {
    if (c->length >= 4000000 || n >= 4000000 - c->length || c->input == -1) return -1;
    char *p = realloc(c->pending, c->length + n + 1);
    if (!p) return -1;
    c->pending = p;
    memcpy(p + c->length, frame, n);
    c->length += n;
    p[c->length++] = '\n';
    return flush(c);
}

int32_t dev_read(struct child *c, uint8_t *out, size_t cap) {
    if (c->sent < c->length && flush(c)) close_fd(&c->input);
    ssize_t n = read(c->output, out, cap);
    if (n < 0 && (errno == EAGAIN || errno == EINTR)) return 0;
    return n > 0 ? (int32_t)n : -1;
}

void dev_signal(struct child *c, int32_t how) {
    if (how == 0) close_fd(&c->input);
    else kill(-c->pid, how == 1 ? SIGTERM : SIGKILL);
}

int64_t dev_reap(struct child *c) {
    close_fd(&c->input); close_fd(&c->output);
    int status = 0;
    /* The group leader remains unreaped until its descendants are stopped. */
    kill(-c->pid, SIGKILL);
    pid_t pid;
    do { pid = waitpid(c->pid, &status, 0); } while (pid < 0 && errno == EINTR);
    free(c->pending); free(c);
    if (pid < 0) return -1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : -WTERMSIG(status);
}
