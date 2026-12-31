/* POSIX and libcurl bindings. A synthetic fixture reaches one numeric loopback
 * hub with a fixed token. A real registration selects its own origin, bearer
 * token and trust once, through dev_live at the end of this file. Neither mode
 * follows a hub redirect, looks up a provider in PATH or starts a shell. */
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include <curl/curl.h>
#include "tls_policy.h"
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <pwd.h>
#include <sched.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <sys/prctl.h>
#include <sys/random.h>
#include <sys/syscall.h>
#elif defined(__APPLE__)
#include <crt_externs.h>
#include <libproc.h>
#include <mach/mach.h>
#include <sys/proc.h>
#endif

/* The users of the bots, in isolation/users.c. */
enum { NO_USER = 65534 };
int32_t dev_users_on(void);
uint32_t dev_users_acting(void);
int dev_users_foreign(uint32_t owner);
void dev_users_last(void);
int dev_users_become(uint32_t uid);
int dev_limits_take(char *out, size_t cap);
int dev_limits_enter(const char *stem);
void dev_users_thread(void);

/* Same clock domain as time.monotonic_ns() on the Linux loopback worker. */
uint64_t dev_elapsed_us(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) return 0;
    return (uint64_t)t.tv_sec * 1000000 + t.tv_nsec / 1000;
}

/* Local offset in seconds east of UTC. The caller rejects unknown offsets. */
int64_t dev_zone_offset(int64_t at) {
    time_t instant = (time_t)at;
    struct tm local;
    tzset();
    if ((int64_t)instant != at || !localtime_r(&instant, &local)) return INT64_MAX;
    return local.tm_gmtoff;
}

int32_t dev_darwin(void) {
#ifdef __APPLE__
    return 1;
#else
    return 0;
#endif
}

static volatile sig_atomic_t stopping;
/* First TERM permits a drain. INT and repeated TERM force the scheduler's
 * normal exit path, which reaps process groups outside the signal handler. */
static void stop(int sig) { stopping = sig == SIGTERM && !stopping ? 1 : 2; }
int32_t dev_stopping(void) { return stopping; }

/* The last word of a process that ends by a trap or a fatal signal: the version
 * and one line, for the next start. Everything it needs is ready beforehand. */
static char crash_version[48];
static size_t crash_version_size;

/* On a full disk the room that the store keeps goes to this line. */
static int crash_put(int fd, const char *text, size_t n) {
    for (size_t at = 0; at < n; ) {
        ssize_t wrote = write(fd, text + at, n - at);
        if (wrote > 0) at += (size_t)wrote;
        else if (wrote == 0 || (errno != EINTR && ((errno != ENOSPC && errno != EDQUOT) || unlink("reserve")))) return 0;
    }
    return 1;
}

static void crash_write(const char *why, size_t n) {
    if (!crash_version_size) return;
    /* It may die while it works for a bot, in that bot's folder. */
    dev_users_last();
    int fd = open("crash.txt", O_CREAT | O_TRUNC | O_WRONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0600);
    if (fd < 0) return;
    (void)(crash_put(fd, crash_version, crash_version_size) && crash_put(fd, why, n) && crash_put(fd, "\n", 1));
    close(fd);
}

static const int crash_fatal[] = {SIGSEGV, SIGBUS, SIGILL, SIGFPE, SIGABRT};
enum { FATAL = sizeof crash_fatal / sizeof *crash_fatal };
static struct sigaction crash_before[FATAL];
static volatile sig_atomic_t crash_named;

/* The runtime has handlers of its own, for a stack that ran out. They come
 * next: a fault happens again on return, and a sent signal is sent again. On
 * macOS a sent signal looks like a fault, so there both are sent again. */
static void crash_signal(int number, siginfo_t *info, void *context) {
    (void)context;
    char why[] = "signal 00";
    why[7] = (char)('0' + number / 10 % 10);
    why[8] = (char)('0' + number % 10);
    if (!crash_named) crash_write(why, sizeof why - 1);
    for (size_t i = 0; i < FATAL; ++i) if (crash_fatal[i] == number) (void)sigaction(number, &crash_before[i], NULL);
    int sent = 1;
#ifndef __APPLE__
    sent = !info || info->si_code <= 0;
#else
    (void)info;
#endif
    if (sent) raise(number);
}

/* Blood's runtime names a trap through this function of libc and then ends the
 * process. It offers no other hook, so the runner has its own copy, which
 * writes the same bytes to the same place. */
int dprintf(int fd, const char *format, ...) {
    char text[2048];
    va_list args;
    va_start(args, format);
    int n = vsnprintf(text, sizeof text, format, args);
    va_end(args);
    if (n < 0) return n;
    size_t size = (size_t)n < sizeof text ? (size_t)n : sizeof text - 1;
    if (fd == STDERR_FILENO && !strncmp(text, "blood trap:", 11)) {
        crash_named = 1;
        crash_write(text, strcspn(text, "\n"));
    }
    for (size_t at = 0; at < size; ) {
        ssize_t wrote = write(fd, text + at, size - at);
        if (wrote < 0 && errno == EINTR) continue;
        if (wrote <= 0) return -1;
        at += (size_t)wrote;
    }
    return n;
}

int32_t dev_crash_guard(const char *version, size_t n) {
    static char stack[65536];
    if (!n || n >= sizeof crash_version - 1) return 0;
    memcpy(crash_version, version, n);
    crash_version[n] = '\n';
    crash_version_size = n + 1;
    stack_t own = {.ss_sp = stack, .ss_size = sizeof stack}, had;
    if (!sigaltstack(NULL, &had) && (had.ss_flags & SS_DISABLE)) (void)sigaltstack(&own, NULL);
    for (size_t i = 0; i < FATAL; ++i) {
        struct sigaction action = {0};
        action.sa_sigaction = crash_signal;
        action.sa_flags = SA_SIGINFO | SA_ONSTACK | SA_NODEFER;
        sigemptyset(&action.sa_mask);
        (void)sigaction(crash_fatal[i], &action, &crash_before[i]);
    }
    return 1;
}

static int local_file(const char *name) {
    struct stat st;
    return !lstat(name, &st) && S_ISREG(st.st_mode) && st.st_uid == getuid() && st.st_nlink == 1;
}

int64_t dev_allocated(const char *p, size_t n) {
    if (!n || n >= PATH_MAX || p[0] == '/' || memchr(p, 0, n)) return -1;
    char path[PATH_MAX];
    memcpy(path, p, n);
    path[n] = 0;
    int fd = open(".", O_RDONLY | O_CLOEXEC | O_DIRECTORY);
    if (fd < 0) return -1;
    char *leaf = path, *sep;
    while ((sep = strchr(leaf, '/'))) {
        *sep = 0;
        if (!*leaf || !strcmp(leaf, "..")) { close(fd); return -1; }
        int next = openat(fd, leaf, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        close(fd);
        if (next < 0) return -1;
        fd = next;
        leaf = sep + 1;
    }
    struct stat st;
    int ok = strcmp(leaf, "..") && !fstatat(fd, leaf, &st, AT_SYMLINK_NOFOLLOW);
    close(fd);
    if (!ok || S_ISLNK(st.st_mode) || st.st_blocks < 0 || st.st_blocks > INT64_MAX / 512) return -1;
    return st.st_blocks * 512;
}

/* The soft limit on open files this process started with, once it has raised
 * its own. */
static rlim_t files_before;

/* A turn holds about six open files. A service on a Mac can start with a limit
 * of 256, which some forty turns use up, while a computer may run 256 at once.
 * This is enough for those with their browsers and idle providers, and macOS
 * takes no more. */
static void raise_open_files(void) {
    enum { WANTED = 10240 };
    struct rlimit most;
    if (files_before || getrlimit(RLIMIT_NOFILE, &most)) return;
    rlim_t before = most.rlim_cur, wanted = most.rlim_max < WANTED ? most.rlim_max : WANTED;
    if (before >= wanted) return;
    most.rlim_cur = wanted;
    if (setrlimit(RLIMIT_NOFILE, &most))
        fprintf(stderr, "Tico runner: the limit on open files stays at %llu: %s\n", (unsigned long long)before, strerror(errno));
    else files_before = before;
}

/* Between fork and exec, after the last open: a command gets the limit this
 * process started with. One that uses select fails on a descriptor over 1024,
 * and one that closes every possible descriptor takes long with a high limit. */
void dev_files_back(void) {
    struct rlimit most;
    if (!files_before || getrlimit(RLIMIT_NOFILE, &most)) return;
    most.rlim_cur = files_before < most.rlim_max ? files_before : most.rlim_max;
    (void)setrlimit(RLIMIT_NOFILE, &most);
}

/* A drain needs the same handlers in a fixture and in a real state folder. */
static int catch_signals(void) {
    raise_open_files();
    signal(SIGPIPE, SIG_IGN);
    /* A parent may leave this ignored. The kernel would then reap our children
     * itself, and their exit codes would be lost. */
    signal(SIGCHLD, SIG_DFL);
    struct sigaction action = {0};
    action.sa_handler = stop;
    action.sa_flags = SA_RESTART;
    sigemptyset(&action.sa_mask);
    sigaddset(&action.sa_mask, SIGTERM);
    sigaddset(&action.sa_mask, SIGINT);
    return !sigaction(SIGTERM, &action, NULL) && !sigaction(SIGINT, &action, NULL);
}

int32_t dev_catch_stop(void) { return catch_signals(); }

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
    return catch_signals();
}

/* Only the fixture's own private root can select a CA. Never relax peer or
 * host verification. Selection happens once before any transfer exists. */
static int tls_mode;
int32_t dev_trust(int32_t mode) {
    if (mode == 2 && !local_file("fixture-system.pem")) return 0;
    if (mode == 3 && !local_file("fixture-bundle.pem")) return 0;
    if (mode < 0 || mode > 3) return 0;
    tls_mode = mode;
    return 1;
}

/* The real endpoint. Written once by dev_live before the first transfer, then
 * only read, so the timer thread needs no lock. Definitions are at the end. */
static struct {
    int active, secure;
    char origin[512], token[4200], ca[PATH_MAX];
} live;
struct transfer;
static int live_key(char *out, size_t cap);
static int live_url(char *out, size_t cap, const char *path, size_t pn);
static int live_headers(struct transfer *t, const char *path, size_t pn, const char *bearer);
static int live_options(CURL *easy);

/* A resumed turn carries the complete history delta in one provider
 * frame. Grow both queues on demand up to the same page limit. */
#define LIVE_PAGE_BYTES (128u * 1024 * 1024)

/* A reply may be as long as cap, but most are short and many wait at once, so
 * the room for one grows with what arrives. */
struct sink {
    uint8_t *p;
    size_t n, room, cap;
    const char *route; /* static label only, never the URL or query string */
    int exceeded;
};
static size_t receive(void *data, size_t sz, size_t count, void *ctx) {
    struct sink *s = ctx;
    if (sz && count > (s->cap - s->n) / sz) {
        if (s->route && !s->exceeded)
            fprintf(stderr, "%s reply exceeds %zu bytes\n", s->route, s->cap);
        s->exceeded = 1;
        return 0;
    }
    if (!(sz * count)) return 0;
    if (s->n + sz * count > s->room) {
        size_t room = s->room ? s->room : 4096;
        while (room < s->n + sz * count) room *= 2;
        if (room > s->cap) room = s->cap;
        uint8_t *more = realloc(s->p, room);
        if (!more) return 0;
        s->p = more;
        s->room = room;
    }
    memcpy(s->p + s->n, data, sz * count);
    s->n += sz * count;
    return sz * count;
}

/* The reply is owned by the transfer until collect. Requests survive across
 * scheduler iterations only through copies held by libcurl. */
struct cadence {
    uint64_t port, period, until, next;
    size_t pn, bn;
    char path[1024], body[64];
    struct transfer *following;
};

struct transfer {
    struct cadence *clock;
    CURL *easy;
    /* The lane owns the connection cache. Both stay NULL until the transfer
     * joins one, which is how the timer tells a started request apart. */
    CURLM *lane, *multi;
    struct curl_slist *headers;
    struct sink reply;
    int scheduled, finished, exclusive, auxiliary;
    /* This request may open one more connection, and it counts as using one. */
    int widens, counted;
    uint64_t due, result;
    struct transfer *next;
};

static void timer_cancel(struct transfer *);

/* Idle handles, the last one used on top. A multi handle owns its connection,
 * so the next request can skip the TCP and TLS handshakes. It also holds
 * descriptors of its own, connected or not, so a request takes one only when
 * it starts and unused ones are closed. The timer thread also prepares and
 * starts transfers, hence the lock. Take it after timer_lock, never before.
 * Thirty turns can all have a first text at once, and a new connection costs
 * each of them a round trip or more, so there is a lane for each turn and one
 * for what else is asked meanwhile. A turn's first look for new input comes
 * before its first text, and nobody waits for it, so it opens the lane. An idle
 * lane costs three descriptors, so those beyond the wanted number are closed,
 * and at most LANES_WANTED are asked for: an upload gives its lane back after a
 * round trip, so more turns than that seldom have one under way together. */
enum { IDLE_LANES = 32, LANES_WANTED = 24, LANE_KEEP_US = 90000000, LANE_SPARE_US = 15000000 };
static pthread_mutex_t lane_lock = PTHREAD_MUTEX_INITIALIZER;
static struct { CURLM *multi; uint64_t at; } idle[IDLE_LANES];
static CURL *spare[IDLE_LANES];
static size_t idle_count, spare_count, lanes_out, lanes_wanted = 1;
static uint64_t handle_reuse;

/* One lane is enough between heartbeats. The rest served a busier moment. */
static void close_idle(uint64_t now) {
    while (idle_count && now - idle[0].at > (idle_count + lanes_out > lanes_wanted ? LANE_SPARE_US : LANE_KEEP_US)) {
        curl_multi_cleanup(idle[0].multi);
        memmove(idle, idle + 1, --idle_count * sizeof *idle);
    }
}

static int take_easy(struct transfer *t) {
    pthread_mutex_lock(&lane_lock);
    if (spare_count) {
        t->easy = spare[--spare_count];
        ++handle_reuse;
    }
    pthread_mutex_unlock(&lane_lock);
    if (!t->easy) t->easy = curl_easy_init();
    return t->easy != NULL;
}

static int take_lane(struct transfer *t) {
    pthread_mutex_lock(&lane_lock);
    if (idle_count && (!t->widens || idle_count + lanes_out >= lanes_wanted)) t->lane = idle[--idle_count].multi;
    t->counted = 1;
    ++lanes_out;
    close_idle(dev_elapsed_us());
    pthread_mutex_unlock(&lane_lock);
    if (t->lane) return 1;
    t->lane = curl_multi_init();
    return t->lane && curl_multi_setopt(t->lane, CURLMOPT_MAXCONNECTS, 1L) == CURLM_OK;
}

/* A stream or a held poll keeps its lane for itself, so no text can use it. */
static void set_apart(struct transfer *t) {
    pthread_mutex_lock(&lane_lock);
    if (t->counted) --lanes_out;
    t->counted = 0;
    pthread_mutex_unlock(&lane_lock);
}

void dev_lanes_wanted(uint64_t turns) {
    pthread_mutex_lock(&lane_lock);
    lanes_wanted = turns < LANES_WANTED ? turns + 1 : LANES_WANTED;
    pthread_mutex_unlock(&lane_lock);
}

/* Requests prepared on an existing handle, counted for the native tests. */
uint64_t dev_lane_reuse(void) {
    pthread_mutex_lock(&lane_lock);
    uint64_t count = handle_reuse;
    pthread_mutex_unlock(&lane_lock);
    return count;
}

/* Only a transfer that never started or read its whole reply leaves a clean
 * connection. Cancelling any other one must close it. */
static void return_lane(struct transfer *t) {
    set_apart(t);
    if (t->multi) curl_multi_remove_handle(t->multi, t->easy);
    if (!t->exclusive && (!t->multi || t->finished)) {
        if (t->easy) curl_easy_reset(t->easy);
        pthread_mutex_lock(&lane_lock);
        /* Read under the lock, so that no lane is newer than this. */
        uint64_t now = dev_elapsed_us();
        if (t->easy && spare_count < IDLE_LANES) {
            spare[spare_count++] = t->easy;
            t->easy = NULL;
        }
        if (t->multi && idle_count < IDLE_LANES) {
            idle[idle_count].multi = t->lane;
            idle[idle_count++].at = now;
            t->lane = NULL;
        }
        close_idle(now);
        pthread_mutex_unlock(&lane_lock);
    }
    if (t->easy) curl_easy_cleanup(t->easy);
    if (t->lane) curl_multi_cleanup(t->lane);
}

static int start(struct transfer *t) {
    if (!take_lane(t) || curl_multi_add_handle(t->lane, t->easy) != CURLM_OK) return 0;
    t->multi = t->lane;
    return 1;
}

/* An idle connection outlives its request. A provider started meanwhile must
 * not inherit it. */
static int private_socket(void *unused, curl_socket_t fd, curlsocktype purpose) {
    (void)unused; (void)purpose;
    return fcntl(fd, F_SETFD, FD_CLOEXEC) < 0 ? CURL_SOCKOPT_ERROR : CURL_SOCKOPT_OK;
}

static void release_transfer(struct transfer *t) {
    return_lane(t);
    curl_slist_free_all(t->headers);
    free(t->reply.p);
    free(t->clock);
    free(t);
}

void dev_drop(struct transfer *t) {
    while (t) {
        if (t->scheduled) timer_cancel(t);
        struct transfer *next = t->clock ? t->clock->following : NULL;
        release_transfer(t);
        t = next;
    }
}

static int add_header(struct transfer *t, const char *line) {
    struct curl_slist *more = curl_slist_append(t->headers, line);
    if (!more) return 0;
    t->headers = more;
    return 1;
}

static int link_patch_path(const char *path, size_t n) {
    if (n < 15 || memcmp(path, "tasks/", 6)) return 0;
    const char *separator = memchr(path + 6, '/', n - 6);
    if (!separator || path + n - separator < 8 || memcmp(separator, "/links/", 7)) return 0;
    const char *start = path + 6;
    for (int i = 0; i < 2; ++i) {
        const char *end = i ? path + n : separator;
        size_t len = (size_t)(end - start);
        if (!len || len > 160 || (len == 1 && *start == '.') ||
            (len == 2 && !memcmp(start, "..", 2))) return 0;
        for (const char *p = start; p < end; ++p) {
            if (!((*p >= 'a' && *p <= 'z') || (*p >= 'A' && *p <= 'Z') ||
                  (*p >= '0' && *p <= '9') || *p == '-' || *p == '_' || *p == '.')) return 0;
        }
        start = separator + 7;
    }
    return 1;
}

/* Browser files, including empty ones, use an octet-stream POST. */
static int browser_file(const char *path, size_t n) {
    static const char prefix[] = "runner-browser-commands/", suffix[] = "/file?name=";
    size_t start = sizeof prefix - 1, size = sizeof suffix - 1;
    if (n <= start || memcmp(path, prefix, start)) return 0;
    const char *end = memchr(path + start, '/', n - start);
    return end && end > path + start && (size_t)(path + n - end) >= size && !memcmp(end, suffix, size);
}

/* A request carries the runner's own token unless the caller names another. */
static struct transfer *prepare_as(const char *bearer, uint64_t port, const char *path, size_t pn,
                                   const char *body, size_t bn, const char *key, size_t kn,
                                   size_t cap) {
    if ((!live.active && (port < 1024 || port > 65535)) || !pn || pn > 3000 || kn > 512) return NULL;
    for (size_t i = 0; i < pn; ++i) if (path[i] <= 32 || path[i] >= 127) return NULL;
    for (size_t i = 0; i < kn; ++i) if (key[i] <= 32 || key[i] >= 127) return NULL;
    struct transfer *t = calloc(1, sizeof *t);
    if (!t) return NULL;
    t->reply.cap = cap;
    if (!take_easy(t)) goto fail;
    int binary = (pn >= 14 && !memcmp(path, "files/uploads?", 14)) || browser_file(path, pn);
    if (!add_header(t, binary ? "Content-Type: application/octet-stream" : "Content-Type: application/json") ||
        !(live.active ? live_headers(t, path, pn, bearer) : add_header(t, "Authorization: Bearer synthetic"))) goto fail;
    char url[3700], header[544];
    if (live.active) {
        if (!live_url(url, sizeof url, path, pn)) goto fail;
    } else {
        snprintf(url, sizeof url, "%s://127.0.0.1:%u/api/v2/%.*s", tls_mode ? "https" : "http", (unsigned)port, (int)pn, path);
    }
    if (kn) {
        snprintf(header, sizeof header, "Idempotency-Key: %.*s", (int)kn, key);
        if (!add_header(t, header)) goto fail;
    } else if (bn || binary) {
        /* The main thread prepares all transfers. Durable retries already have stable
         * keys from the outbox. Other POSTs get distinct request IDs. */
        static unsigned long long serial;
        char fresh[33];
        if (live.active) {
            if (!live_key(fresh, sizeof fresh)) goto fail;
            snprintf(header, sizeof header, "Idempotency-Key: %s", fresh);
        } else {
            snprintf(header, sizeof header, "Idempotency-Key: dev:%ld:%llu:%llu",
                     (long)getpid(), (unsigned long long)dev_elapsed_us(), ++serial);
        }
        if (!add_header(t, header)) goto fail;
    }
#define SET(opt, val) if (curl_easy_setopt(t->easy, CURLOPT_##opt, val) != CURLE_OK) goto fail
    SET(URL, url);
    if (live.active) {
        if (!live_options(t->easy)) goto fail;
    } else {
        if (tls_mode) {
            SET(SSL_VERIFYPEER, 1L);
            SET(SSL_VERIFYHOST, 2L);
            if (tls_mode == 2) SET(CAINFO, "fixture-system.pem");
            if (tls_mode == 3) SET(CAINFO, "fixture-bundle.pem");
        }
        SET(PROXY, "");
        SET(NOPROXY, "*");
        SET(TIMEOUT_MS, 2000L);
    }
    SET(NOSIGNAL, 1L);
    SET(SOCKOPTFUNCTION, private_socket);
    /* A hub can close an idle connection just as a request leaves. libcurl then
     * sends that request once more, with the same key. A real hub answers a key
     * it has seen before as it did the first time, so any request with a key may
     * use an open connection. Without one, each input poll and lease renewal
     * would pay for a handshake, and close a connection a first text could use.
     * The development hub's own keys promise nothing, so there it connects afresh. */
    if (!live.active && !kn && (bn || binary)) SET(FRESH_CONNECT, 1L);
    SET(HTTPHEADER, t->headers);
    SET(WRITEFUNCTION, receive);
    SET(WRITEDATA, &t->reply);
    if (bn || binary) {
        SET(POSTFIELDSIZE_LARGE, (curl_off_t)bn);
        SET(COPYPOSTFIELDS, bn ? body : "");
        if (bn && link_patch_path(path, pn)) SET(CUSTOMREQUEST, "PATCH");
    }
#undef SET
    return t;
fail:
    dev_drop(t);
    return NULL;
}

static struct transfer *prepare(uint64_t port, const char *path, size_t pn,
                                const char *body, size_t bn, const char *key, size_t kn, size_t cap) {
    return prepare_as(NULL, port, path, pn, body, bn, key, kn, cap);
}

/* The upper word is the HTTP status, lower word the response length. */
static uint64_t collect(struct transfer *t, uint8_t *out, size_t cap) {
    long status = 0;
    if (t->reply.n > cap || curl_easy_getinfo(t->easy, CURLINFO_RESPONSE_CODE, &status)) return 0;
    if (t->reply.n) memcpy(out, t->reply.p, t->reply.n);
    return ((uint64_t)status << 32) | t->reply.n;
}

void *dev_submit(uint64_t port, const char *path, size_t pn, const char *body, size_t bn,
                 const char *key, size_t kn) {
    static const char poll[] = "runner-browser-commands?wait=25";
    static const char prefix[] = "runner-browser-commands/";
    int browser_poll = pn == sizeof poll - 1 && !memcmp(path, poll, pn);
    int browser_report = pn > sizeof prefix - 1 + 7 && !memcmp(path, prefix, sizeof prefix - 1)
                         && !memcmp(path + pn - 7, "/report", 7);
    static const char desired[] = "runners/desired?";
    int discovery = pn >= sizeof desired - 1 && !memcmp(path, desired, sizeof desired - 1);
    /* The async turn report needs the same listing capacity as worktree
     * actions. Several hundred link details can exceed the small reply cap. */
    static const char worktrees[] = "runners/me/worktrees";
    /* A real run asks these three without waiting. Their replies carry whole
     * assignments and turns. */
    static const char *const large[] = {worktrees, "runners/assignments", "runners/heartbeat", "jobs/claim"};
    /* A settled turn is answered with the whole message it posted. */
    int listing = pn >= 9 && !memcmp(path + pn - 9, "/complete", 9);
    /* An input poll may name a voice phase and carry a long recap. */
    const char *query = memchr(path, '?', pn);
    size_t route_len = query ? (size_t)(query - path) : pn;
    int inputs = route_len >= 7 && !memcmp(path + route_len - 7, "/inputs", 7);
    for (size_t i = 0; i < sizeof large / sizeof *large; ++i)
        listing |= pn == strlen(large[i]) && !memcmp(path, large[i], pn);
    /* One 25 MB binary upload requires over 33 MB of base64 plus JSON. */
    size_t limit = browser_poll ? 36000000 :
        (discovery || listing || inputs ? 2000000 : 65536);
    /* Claims carry up to fifty history rows, including a second copy of
     * the latest message. Only grow these sinks as the data arrives. */
    int claim = live.active && pn == 10 && !memcmp(path, "jobs/claim", 10);
    int attempt = live.active && route_len > 9 && !memcmp(path, "attempts/", 9);
    int messages = attempt && inputs;
    int completion = attempt && pn > 18 && !memcmp(path + pn - 9, "/complete", 9);
    if (claim) limit = LIVE_PAGE_BYTES;
    if (messages) limit = 32000000;
    if (completion) limit = 8000000;
    struct transfer *t = prepare(port, path, pn, body, bn, key, kn, limit);
    if (!t) return NULL;
    if (live.active) t->reply.route = claim ? "jobs/claim" : messages ? "attempts/*/inputs" :
        completion ? "attempts/*/complete" : "hub";
    /* A stalled transfer normally retries under the same one-minute key.
     * A progressing history page can take longer. Leave time to start
     * work before the hub's 90-second lease expires. */
    if ((claim || messages) &&
        (curl_easy_setopt(t->easy, CURLOPT_LOW_SPEED_LIMIT, 1L) ||
         curl_easy_setopt(t->easy, CURLOPT_LOW_SPEED_TIME, 10L) ||
         curl_easy_setopt(t->easy, CURLOPT_TIMEOUT_MS, claim ? 75000L : 50000L))) {
        dev_drop(t);
        return NULL;
    }
    if ((browser_poll || browser_report || browser_file(path, pn)) &&
        curl_easy_setopt(t->easy, CURLOPT_TIMEOUT_MS, browser_poll ? 40000L : 30000L)) {
        dev_drop(t);
        return NULL;
    }
    /* What a turn's result waits for. A request that a cut network lost is given
     * up after ten seconds, as the old runner did, and not after the usual 15. */
    static const char *const result[] = {"/events", "/complete", "/capture", "/thread", "/ack"};
    for (size_t i = 0; live.active && i < sizeof result / sizeof *result; ++i) {
        size_t n = strlen(result[i]);
        if (pn <= 9 + n || memcmp(path, "attempts/", 9) || memcmp(path + pn - n, result[i], n)) continue;
        if (curl_easy_setopt(t->easy, CURLOPT_TIMEOUT_MS, 10000L)) {
            dev_drop(t);
            return NULL;
        }
    }
    t->widens = live.active && inputs;
    if (!start(t)) {
        dev_drop(t);
        return NULL;
    }
    if (browser_poll) set_apart(t);
    return t;
}

/* The run loop arms this once. From then on a hub that cannot be reached makes
 * every blocking call fail at once, so active turns never sit out a timeout.
 * Only a call that does not block can find the hub again. */
static _Atomic int watch_armed, hub_lost;

int32_t dev_hub_watch(int32_t arm) {
    if (arm > 0) { hub_lost = 0; watch_armed = 1; }
    if (arm < 0) watch_armed = 0;
    return live.active && watch_armed && hub_lost;
}

static void note_hub(CURLcode code) {
    if (code == CURLE_OK) hub_lost = 0;
    if (code == CURLE_COULDNT_CONNECT || code == CURLE_COULDNT_RESOLVE_HOST || code == CURLE_COULDNT_RESOLVE_PROXY ||
        code == CURLE_SSL_CONNECT_ERROR || code == CURLE_OPERATION_TIMEDOUT) hub_lost = 1;
}

static uint64_t perform(struct transfer *t) {
    if (t->finished) return 1;
    int active = 0;
    if (curl_multi_perform(t->multi, &active) != CURLM_OK) return 0;
    if (active) return UINT64_MAX;
    int left = 0;
    CURLMsg *result = curl_multi_info_read(t->multi, &left);
    if (!t->auxiliary && result && result->msg == CURLMSG_DONE) note_hub(result->data.result);
    if (!result || result->msg != CURLMSG_DONE || result->data.result != CURLE_OK) return 0;
    t->finished = 1;
    return 1;
}

/* Block until the whole reply is in memory. The caller asks for its size,
 * copies it once, then drops the transfer. NULL means the exchange failed. */
void *dev_exchange(uint64_t port, const char *method, size_t mn, const char *path, size_t pn,
                   const char *body, size_t bn, const char *key, size_t kn, uint64_t cap) {
    /* Ordinary hub calls leave the method implicit. Managed tools specify a
     * verb from this list. Never pass a borrowed slice to CURLOPT_CUSTOMREQUEST. */
    const char *verb = NULL;
    if (mn) {
        if (mn == 3 && !memcmp(method, "GET", 3)) verb = "GET";
        else if (mn == 4 && !memcmp(method, "POST", 4)) verb = "POST";
        else if (mn == 3 && !memcmp(method, "PUT", 3)) verb = "PUT";
        else if (mn == 5 && !memcmp(method, "PATCH", 5)) verb = "PATCH";
        else if (mn == 6 && !memcmp(method, "DELETE", 6)) verb = "DELETE";
        else return NULL;
        if (!strcmp(verb, "GET") && bn) return NULL;
        if (!strcmp(verb, "DELETE")) bn = 0;
        else if (!bn && strcmp(verb, "GET")) { body = "{}"; bn = 2; }
    }
    if (dev_hub_watch(0)) return NULL;
    struct transfer *t = prepare(port, path, pn, body, bn, key, kn, (size_t)cap);
    if (!t) return NULL;
    /* A bodyless DELETE is still a write. prepare handles writes with bodies. */
    if (verb && (curl_easy_setopt(t->easy, CURLOPT_CUSTOMREQUEST, verb) != CURLE_OK ||
                 (!kn && !strcmp(verb, "DELETE") &&
                  curl_easy_setopt(t->easy, CURLOPT_FRESH_CONNECT, 1L) != CURLE_OK))) {
        dev_drop(t);
        return NULL;
    }
    /* Every turn waits here with the caller, so a silent network gets less
     * time to connect than an operator's command gives it. */
    if (live.active && watch_armed) curl_easy_setopt(t->easy, CURLOPT_CONNECTTIMEOUT_MS, 3000L);
    /* A job's files can be many megabytes. They may take minutes, as long as
     * bytes still move. */
    if (live.active && (cap > 2000000 || bn > 1000000)) {
        curl_easy_setopt(t->easy, CURLOPT_TIMEOUT_MS, 900000L);
        curl_easy_setopt(t->easy, CURLOPT_LOW_SPEED_LIMIT, 1L);
        curl_easy_setopt(t->easy, CURLOPT_LOW_SPEED_TIME, 60L);
    }
    uint64_t state = start(t) ? UINT64_MAX : 0;
    while (state == UINT64_MAX) {
        state = perform(t);
        if (state == UINT64_MAX && curl_multi_poll(t->multi, NULL, 0, 1000, NULL) != CURLM_OK) state = 0;
    }
    if (state == 1) return t;
    dev_drop(t);
    return NULL;
}

/* A call from code that keeps no transfer of its own. Asking again with the
 * same path, key and body finds the one already on its way, so the caller can
 * leave and come back. dev_watch_asks moves these along. Main thread only. */
struct ask {
    struct transfer *t;
    char *words;
    size_t size, pn, kn;
    int told;
    uint64_t result, asked;
    struct ask *next;
};
static struct ask *asks;

/* An answer no one came back for is dropped, and a read is only good while it
 * is fresh. A write keeps its answer longer, because its caller may look again
 * minutes later and must not send it twice. */
enum { ASK_KEEP_US = 600000000, ASK_FRESH_US = 60000000 };

void dev_ask_close(struct ask *a) {
    struct ask **at = &asks;
    while (*at && *at != a) at = &(*at)->next;
    if (!*at) return;
    *at = a->next;
    dev_drop(a->t);
    free(a->words);
    free(a);
}

static void ask_move(struct ask *a) {
    if (a->result == UINT64_MAX) a->result = perform(a->t);
}

static struct ask *ask_send(uint64_t port, const char *path, size_t pn, const char *body, size_t bn,
                            const char *key, size_t kn, size_t cap) {
    struct ask *a = calloc(1, sizeof *a);
    if (!a) return NULL;
    a->size = pn + kn + bn;
    a->words = malloc(a->size + 1);
    a->t = a->words ? prepare(port, path, pn, body, bn, key, kn, cap) : NULL;
    if (!a->t || !start(a->t)) {
        if (a->t) dev_drop(a->t);
        free(a->words);
        free(a);
        return NULL;
    }
    memcpy(a->words, path, pn);
    if (kn) memcpy(a->words + pn, key, kn);
    if (bn) memcpy(a->words + pn + kn, body, bn);
    a->pn = pn;
    a->kn = kn;
    a->result = UINT64_MAX;
    a->asked = dev_elapsed_us();
    a->next = asks;
    asks = a;
    return a;
}

void *dev_ask(uint64_t port, const char *path, size_t pn, const char *body, size_t bn,
              const char *key, size_t kn, uint64_t cap) {
    uint64_t now = dev_elapsed_us();
    struct ask *found = NULL;
    for (struct ask *a = asks, *next; a; a = next) {
        next = a->next;
        int same = !a->told && a->size == pn + kn + bn && a->pn == pn && a->kn == kn && !memcmp(a->words, path, pn) &&
                   (!kn || !memcmp(a->words + pn, key, kn)) && (!bn || !memcmp(a->words + pn + kn, body, bn));
        uint64_t keep = same && !kn && !bn ? ASK_FRESH_US : ASK_KEEP_US;
        if (a->result != UINT64_MAX && now - a->asked > keep) dev_ask_close(a);
        else if (same) found = a;
    }
    if (!found) return ask_send(port, path, pn, body, bn, key, kn, (size_t)cap);
    found->asked = now;
    return found;
}

/* The same without anyone who wants the answer. */
void dev_tell(uint64_t port, const char *path, size_t pn, const char *body, size_t bn, const char *key, size_t kn) {
    struct ask *a = ask_send(port, path, pn, body, bn, key, kn, 65536);
    if (a) a->told = 1;
}

/* UINT64_MAX means pending, zero failed, n + 1 an answer of n bytes. */
uint64_t dev_ask_size(struct ask *a) {
    ask_move(a);
    return a->result == 1 ? a->t->reply.n + 1 : a->result;
}

uint64_t dev_ask_reply(struct ask *a, uint8_t *out, size_t cap) {
    return collect(a->t, out, cap);
}

/* How many are still on their way. */
uint64_t dev_asks_open(void) {
    uint64_t count = 0;
    for (struct ask *a = asks; a; a = a->next) count += a->result == UINT64_MAX;
    return count;
}

/* The sharing computer asks its own hub what address the relay sees.
 * Ask each family separately and never reuse a socket of the other family. */
void *dev_exit_seen(uint64_t port, int32_t family) {
    static const char route[] = "runners/me/browser-exit/seen";
    if (!live.active || (family != 4 && family != 6)) return NULL;
    struct transfer *t = dev_submit(port, route, sizeof route - 1, "", 0, "", 0);
    if (!t) return NULL;
    t->auxiliary = 1;
    t->exclusive = 1;
    set_apart(t);
    if (curl_easy_setopt(t->easy, CURLOPT_PROXY, "") ||
        curl_easy_setopt(t->easy, CURLOPT_NOPROXY, "*") ||
        curl_easy_setopt(t->easy, CURLOPT_IPRESOLVE, family == 4 ? CURL_IPRESOLVE_V4 : CURL_IPRESOLVE_V6) ||
        curl_easy_setopt(t->easy, CURLOPT_FRESH_CONNECT, 1L) ||
        curl_easy_setopt(t->easy, CURLOPT_TIMEOUT_MS, 10000L)) {
        dev_drop(t);
        return NULL;
    }
    return t;
}

/* WebSockets connect directly to the registered hub or fixture. TLS
 * verification and cancellation follow the normal transfer path. The
 * Blood caller performs the HTTP upgrade and WebSocket framing. */
void *dev_channel(uint64_t port) {
    static const char route[] = "runners/me/browser-exit/tunnels";
    struct transfer *t = dev_submit(port, route, sizeof route - 1, "", 0, "", 0);
    if (!t) return NULL;
    t->exclusive = 1;
    set_apart(t);
    if (curl_easy_setopt(t->easy, CURLOPT_PROXY, "") ||
        curl_easy_setopt(t->easy, CURLOPT_NOPROXY, "*") ||
        curl_easy_setopt(t->easy, CURLOPT_CONNECT_ONLY, 1L) ||
        curl_easy_setopt(t->easy, CURLOPT_FRESH_CONNECT, 1L) ||
        curl_easy_setopt(t->easy, CURLOPT_HTTP_VERSION, CURL_HTTP_VERSION_1_1)) {
        dev_drop(t);
        return NULL;
    }
    return t;
}

int32_t dev_channel_ready(struct transfer *t) {
    uint64_t result = perform(t);
    return result == UINT64_MAX ? 0 : result ? 1 : -1;
}

int32_t dev_channel_read(struct transfer *t, uint8_t *dst, size_t cap) {
    size_t n = 0;
    CURLcode rc = curl_easy_recv(t->easy, dst, cap, &n);
    return rc == CURLE_AGAIN ? 0 : rc == CURLE_OK && n ? (int32_t)n : -1;
}

int32_t dev_channel_write(struct transfer *t, const uint8_t *src, size_t size) {
    size_t n = 0;
    CURLcode rc = curl_easy_send(t->easy, src, size, &n);
    return rc == CURLE_AGAIN ? 0 : rc == CURLE_OK && n ? (int32_t)n : -1;
}

int32_t dev_channel_random(uint8_t *out, size_t cap) {
    if (cap != 4 && cap != 16) return -1;
#ifdef __APPLE__
    arc4random_buf(out, cap);
    return 0;
#else
    return getrandom(out, cap, 0) == (ssize_t)cap ? 0 : -1;
#endif
}

/* Drive delayed HTTP transfers independently of synchronous local work.
 * Blood selects the route, period and authorization horizon. A response
 * stays readable until collected. A subsequent request can fire only if
 * the caller has not yet collected the last one and its deadline permits.
 * Only the private libcurl handle crosses threads. Never keep Blood memory.
 * At most one timer worker exists, and cancellation waits only for a
 * nonblocking curl_multi_perform iteration. */
static pthread_mutex_t timer_lock = PTHREAD_MUTEX_INITIALIZER;
#ifdef __APPLE__
static pthread_cond_t timer_event = PTHREAD_COND_INITIALIZER;
#else
static pthread_cond_t timer_event;
static pthread_once_t init_event = PTHREAD_ONCE_INIT;
static void init_timer_event(void) {
    pthread_condattr_t attr;
    pthread_condattr_init(&attr);
    pthread_condattr_setclock(&attr, CLOCK_MONOTONIC);
    pthread_cond_init(&timer_event, &attr);
    pthread_condattr_destroy(&attr);
}
#endif
static struct transfer *timers;
static int timer_running;

static void timer_cancel(struct transfer *t) {
    pthread_mutex_lock(&timer_lock);
    struct transfer **entry = &timers;
    while (*entry && *entry != t) entry = &(*entry)->next;
    if (*entry) *entry = t->next;
    pthread_cond_signal(&timer_event);
    pthread_mutex_unlock(&timer_lock);
}

/* Detach any transfer which started before collection. Clearing the timer
 * under this same lock prevents a duplicate launch during consumption. */
void *dev_successor(struct transfer *t) {
    if (!t->scheduled) return NULL;
    pthread_mutex_lock(&timer_lock);
    struct transfer *next = t->clock->following;
    t->clock->following = NULL;
    t->clock->next = 0;
    pthread_mutex_unlock(&timer_lock);
    return next;
}

static void repeat_transfer(struct cadence *c, uint64_t now) {
    /* Every repeated POST gets its own key. Creation with an explicit key
     * never touches the main thread's monotonically increasing serial. */
    char key[96];
    static unsigned long long seq;
    /* Process IDs and uptime repeat across reboots, so a real hub gets a random key. */
    char fresh[33] = "";
    if (live.active && !live_key(fresh, sizeof fresh)) return;
    int n = live.active ? snprintf(key, sizeof key, "timer:%s", fresh) :
        snprintf(key, sizeof key, "timer:%ld:%llu:%llu",
                 (long)getpid(), (unsigned long long)now, ++seq);
    struct transfer *t = prepare(c->port, c->path, c->pn, c->body, c->bn, key, (size_t)n, 65536);
    if (!t) return;
    t->clock = malloc(sizeof *t->clock);
    if (!t->clock || (!live.active && curl_easy_setopt(t->easy, CURLOPT_FRESH_CONNECT, 1L))) { release_transfer(t); return; }
    *t->clock = *c;
    t->clock->next = now + c->period;
    t->due = now;
    t->result = UINT64_MAX;
    t->scheduled = 1;
    t->next = timers;
    timers = t;
    c->following = t;
}

static void *time_transfers(void *unused) {
    (void)unused;
    dev_users_thread();
    pthread_mutex_lock(&timer_lock);
    while (timers) {
        uint64_t now = dev_elapsed_us(), wake = UINT64_MAX;
        for (struct transfer *t = timers; t; t = t->next) {
            struct cadence *c = t->clock;
            if (t->result != UINT64_MAX) {
                if (c->next && c->next < c->until && now < c->until) {
                    if (now >= c->next) {
                        repeat_transfer(c, now);
                        c->next = 0;
                        wake = now;
                    } else if (c->next < wake) wake = c->next;
                }
                continue;
            }
            if (now >= t->due) {
                if (now >= c->until) { t->result = 0; c->next = 0; continue; }
                if (!t->multi && !start(t)) { t->result = 0; continue; }
                t->result = perform(t);
                if (t->result != UINT64_MAX) {
                    long status = 0;
                    if (t->result == 1) curl_easy_getinfo(t->easy, CURLINFO_RESPONSE_CODE, &status);
                    if (status >= 300 && status < 500 && status != 408 && status != 429) c->next = 0;
                    if (c->next && c->next < c->until && c->next < wake) wake = c->next;
                    continue;
                }
                t->due = now + 1000;
            }
            if (t->due < wake) wake = t->due;
        }
        if (wake == UINT64_MAX) {
            pthread_cond_wait(&timer_event, &timer_lock);
            continue;
        }
        now = dev_elapsed_us();
        uint64_t us = wake > now ? wake - now : 1;
        struct timespec until = {0};
#ifndef __APPLE__
        clock_gettime(CLOCK_MONOTONIC, &until);
#endif
        until.tv_nsec += (long)(us % 1000000) * 1000;
        until.tv_sec += us / 1000000 + until.tv_nsec / 1000000000;
        until.tv_nsec %= 1000000000;
#ifdef __APPLE__
        pthread_cond_timedwait_relative_np(&timer_event, &timer_lock, &until);
#else
        pthread_cond_timedwait(&timer_event, &timer_lock, &until);
#endif
    }
    timer_running = 0;
    pthread_mutex_unlock(&timer_lock);
    return NULL;
}

void *dev_schedule(uint64_t port, const char *path, size_t pn, const char *body, size_t bn,
                   uint64_t delay_ms, uint64_t period_ms, uint64_t span_ms) {
    if (pn > sizeof(((struct cadence *)0)->path) || bn > sizeof(((struct cadence *)0)->body) || period_ms > 86400000 ||
        span_ms > 86400000 || delay_ms > span_ms) return NULL;
    struct transfer *t = prepare(port, path, pn, body, bn, "", 0, 65536);
    if (!t) return NULL;
    uint64_t now = dev_elapsed_us();
    t->due = now + delay_ms * 1000;
    t->result = UINT64_MAX;
    struct cadence *clock = t->clock = calloc(1, sizeof *clock);
    if (!clock) { dev_drop(t); return NULL; }
    clock->port = port;
    clock->pn = pn;
    clock->bn = bn;
    memcpy(clock->path, path, pn);
    memcpy(clock->body, body, bn);
    clock->period = period_ms * 1000;
    clock->until = now + span_ms * 1000;
    clock->next = period_ms ? t->due + clock->period : 0;
#ifndef __APPLE__
    pthread_once(&init_event, init_timer_event);
#endif
    pthread_mutex_lock(&timer_lock);
    if (!timer_running) {
        pthread_t thread;
        if (pthread_create(&thread, NULL, time_transfers, NULL)) {
            pthread_mutex_unlock(&timer_lock);
            dev_drop(t);
            return NULL;
        }
        pthread_detach(thread);
        timer_running = 1;
    }
    t->scheduled = 1;
    t->next = timers;
    timers = t;
    pthread_cond_signal(&timer_event);
    pthread_mutex_unlock(&timer_lock);
    return t;
}

/* Return ownership of an unexpired one-shot without racing the first
 * curl call. A due request remains live even if the timer thread has not
 * reached it yet. In both cases the caller still owns the handle. */
int32_t dev_disarm(struct transfer *t) {
    if (!t || !t->scheduled) return 0;
    pthread_mutex_lock(&timer_lock);
    int early = !t->clock->period && !t->multi && t->result == UINT64_MAX &&
                dev_elapsed_us() < t->due;
    if (early) t->result = 0;
    pthread_mutex_unlock(&timer_lock);
    return early;
}

/* Poll an unscheduled request without allocating a second maximum
 * sized buffer. UINT64_MAX means pending, zero failed, n+1 completed. */
uint64_t dev_poll_size(struct transfer *t) {
    uint64_t state = perform(t);
    return state == 1 ? t->reply.n + 1 : state;
}

uint64_t dev_copy_reply(struct transfer *t, uint8_t *out, size_t cap) {
    return collect(t, out, cap);
}

int32_t dev_reply_exceeded(struct transfer *t) { return t->reply.exceeded; }

/* A read with one attempt's own token. It shares the connections of the other
 * requests, because a hub on another continent makes a new one expensive. */
void *dev_read_as(const char *path, size_t pn, const char *token, size_t tn) {
    char bearer[4200];
    if (!live.active || !tn || tn >= sizeof bearer) return NULL;
    for (size_t i = 0; i < tn; ++i) if (token[i] <= 32 || token[i] >= 127) return NULL;
    memcpy(bearer, token, tn);
    bearer[tn] = 0;
    struct transfer *t = prepare_as(bearer, 0, path, pn, "", 0, "", 0, 1000000);
    if (t && !start(t)) { dev_drop(t); return NULL; }
    return t;
}

/* The seconds a finished reply asks to be left alone, or zero. */
uint64_t dev_retry_after(struct transfer *t) {
    curl_off_t wait = 0;
    return !curl_easy_getinfo(t->easy, CURLINFO_RETRY_AFTER, &wait) && wait > 0 ? (uint64_t)wait : 0;
}

uint64_t dev_progress(struct transfer *t, uint8_t *out, size_t cap) {
    uint64_t result;
    if (t->scheduled) {
        pthread_mutex_lock(&timer_lock);
        result = t->result;
        pthread_mutex_unlock(&timer_lock);
    } else {
        result = perform(t);
    }
    return result == 1 ? collect(t, out, cap) : result;
}

enum { MODEL_LANES = 8 };
struct child {
    pid_t pid;
    int input, output, lease, tool_fd;
    /* The file with what the command said on its error output, and how much of
     * it was read. It is open only while the command starts, because hundreds
     * of turns would otherwise use up the runner's open files. */
    int errors;
    char *errors_file;
    off_t told;
    char *lease_file;
    /* Inherited sockets. A browser has the first, a model child up to all. */
    int lanes[MODEL_LANES];
    size_t sent, length;
    int close_after_write;
    char *pending;
};

/* The number is meaningful in the fake peer only. The runner closes
 * its read descriptor immediately after fork. */
static void close_lanes(int *fds) {
    for (size_t i = 0; i < MODEL_LANES; ++i) if (fds[i] >= 0) { close(fds[i]); fds[i] = -1; }
}

int32_t dev_tool_fd(struct child *c) { return c->tool_fd; }

int32_t dev_tool_lease(struct child *c, uint8_t *out, size_t cap) {
    if (!c || !cap) return 0;
    int n = 0;
    if (c->lease_file) n = snprintf((char *)out, cap, "tico-file:%s", c->lease_file);
    else if (c->tool_fd >= 3) n = snprintf((char *)out, cap, "tico-file:/dev/fd/%d", c->tool_fd);
    return n > 0 && (size_t)n < cap ? (int32_t)n : 0;
}

/* The path is read once. After an update the kernel names the file this
 * process started from, which is gone, and not the one that took its place. */
int32_t dev_self_path(uint8_t *dst, size_t cap) {
#ifdef __APPLE__
    static char kept[PROC_PIDPATHINFO_MAXSIZE];
#else
    static char kept[PATH_MAX];
#endif
    static size_t size;
    if (!size) {
#ifdef __APPLE__
        /* Darwin rejects buffers larger than PROC_PIDPATHINFO_MAXSIZE. */
        if (proc_pidpath(getpid(), kept, sizeof kept) <= 0) return 0;
        size_t n = strnlen(kept, sizeof kept);
#else
        ssize_t n = readlink("/proc/self/exe", kept, sizeof kept);
#endif
        if (n <= 0 || (size_t)n >= sizeof kept || kept[0] != '/') return 0;
        size = (size_t)n;
    }
    if (size >= cap) return 0;
    memcpy(dst, kept, size);
    return (int32_t)size;
}

/* The name this process was started by, or 0. A turn's folder holds a link
 * called gh that leads here, and only the name tells the two apart. */
int32_t dev_invoked_as(uint8_t *dst, size_t cap) {
    char name[PATH_MAX];
    size_t n = 0;
#ifdef __APPLE__
    char ***words = _NSGetArgv();
    if (!words || !*words || !(*words)[0]) return 0;
    n = strnlen((*words)[0], sizeof name);
    if (n < sizeof name) memcpy(name, (*words)[0], n);
#else
    int fd = open("/proc/self/cmdline", O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    while (n < sizeof name) {
        ssize_t got = read(fd, name + n, sizeof name - n);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) break;
        n += (size_t)got;
        if (memchr(name, 0, n)) break;
    }
    close(fd);
    n = strnlen(name, n);
#endif
    if (!n || n >= sizeof name || n > cap) return 0;
    memcpy(dst, name, n);
    return (int32_t)n;
}

/* A real lease holds a bearer. Name it by a number that changes with it, and
 * never repeat any part of it. The number stays inside this process. */
static int32_t lease_number(int fd, off_t size) {
    char token[4097];
    ssize_t n = pread(fd, token, sizeof token, 0);
    if (n <= 0 || n != size) return 0;
    uint64_t sum = 14695981039346656037ULL;
    for (ssize_t i = 0; i < n; ++i) {
        if (token[i] <= 32 || token[i] >= 127) return 0;
        sum = (sum ^ (unsigned char)token[i]) * 1099511628211ULL;
    }
    return (int32_t)((sum ^ sum >> 32) & 0x3fffffff) + 1;
}

/* Only a read-only, private, unlinked inode can convey a turn: a numeric
 * marker in a fixture, a bearer against a real hub. No environment
 * credentials or paths are read here. */
int32_t dev_tool_turn(uint64_t number) {
    if (live.active && number == 0) {
        static const char scheme[] = "tico-file:";
        if (strncmp(live.token, scheme, sizeof scheme - 1)) return 0;
        const char *path = live.token + sizeof scheme - 1;
        if (path[0] != '/') return 0;
        int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
        if (fd < 0) return 0;
        struct stat st;
        int32_t turn = (!fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_uid == getuid() &&
                        !(st.st_mode & 077) && st.st_size > 0 && st.st_size <= 4096)
            ? lease_number(fd, st.st_size) : 0;
        close(fd);
        return turn;
    }
    if (number < 3 || number > INT_MAX) return 0;
    int fd = (int)number;
    struct stat st;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != getuid() || st.st_nlink ||
        (st.st_mode & 077) || (fcntl(fd, F_GETFL) & O_ACCMODE) != O_RDONLY) return 0;
    if (live.active) return st.st_size > 0 && st.st_size <= 4096 ? lease_number(fd, st.st_size) : 0;
    if (st.st_size < 2 || st.st_size > 9) return 0;
    char marker[10];
    ssize_t n = pread(fd, marker, sizeof marker, 0);
    if (n != st.st_size || marker[0] != 'a' || marker[1] == '0') return 0;
    int turn = 0;
    for (ssize_t i = 1; i < n; i++) {
        if (marker[i] < '0' || marker[i] > '9') return 0;
        turn = turn * 10 + marker[i] - '0';
    }
    return turn;
}

/* Check the runner's own synthetic process group before parking or
 * reassigning its lease marker. Never inspect environment or command lines.
 * This is a snapshot. A new helper can still start after the check. */
int32_t dev_alone(struct child *c) {
    if (!c || c->pid <= 1 || getpgid(c->pid) != c->pid) return 0;
#ifdef __linux__
    DIR *dir = opendir("/proc");
    if (!dir) return 0;
    int found = 0;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(dir);
        if (!entry) {
            if (errno) found = 0;
            break;
        }
        char *end;
        long value = strtol(entry->d_name, &end, 10);
        if (*end || value <= 0 || value > INT_MAX) continue;
        pid_t group = getpgid((pid_t)value);
        if (group < 0 && errno != ESRCH) { found = 0; break; }
        if (group != c->pid) continue;
        if ((pid_t)value != c->pid) { found = 0; break; }
        found = 1;
    }
    closedir(dir);
    return found && getpgid(c->pid) == c->pid;
#elif defined(__APPLE__)
    pid_t members[2] = {0};
    int count = proc_listpids(PROC_PGRP_ONLY, (uint32_t)c->pid, members, sizeof members);
    return count == (int)sizeof(pid_t) && members[0] == c->pid;
#else
    return 0;
#endif
}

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

/* A fresh anonymous inode for each provider. It holds a synthetic attempt
 * marker, or in real mode the attempt's bearer token. A named one that a
 * killed runner leaves goes at the next start. */
int32_t dev_lease(struct child *c, const char *id, size_t n) {
    if (c->lease < 0) return n ? -1 : 0;
    if (!n) return ftruncate(c->lease, 0) ? -1 : 0;
    struct stat st;
    if (n > 4096 || memchr(id, 0, n) || fstat(c->lease, &st) || st.st_size) return -1;
    return pwrite(c->lease, id, n, 0) == (ssize_t)n ? 0 : -1;
}

/* The runner stores only the original directory identity in its own record.
 * Directory descriptors pin each level. Every old entry goes to a new
 * private archive, including late edits and a swapped symlink itself. */
static int personal_dir(int parent, const char *leaf) {
    int fd = openat(parent, leaf, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    struct stat st;
    if (fd < 0) return -1;
    if (fstat(fd, &st) || st.st_uid != getuid() || (st.st_mode & 077)) {
        close(fd);
        return -1;
    }
    return fd;
}

static int same_copy(int fd, const char *owner, size_t n) {
    struct stat st;
    char stamp[64];
    if (fd < 0 || fstat(fd, &st) || !n || n >= sizeof stamp) return 0;
    int len = snprintf(stamp, sizeof stamp, "%llu:%llu",
                       (unsigned long long)st.st_dev, (unsigned long long)st.st_ino);
    return len == (int)n && !memcmp(stamp, owner, n);
}

static int copy_record(const char *key, char *owner, size_t cap) {
    int dir = personal_dir(AT_FDCWD, "personal-copies");
    if (dir < 0) return -1;
    int fd = openat(dir, key, O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
    close(dir);
    if (fd < 0) return -1;
    struct stat st;
    ssize_t n = -1;
    if (!fstat(fd, &st) && st.st_uid == getuid() && S_ISREG(st.st_mode) &&
        st.st_nlink == 1 && st.st_size > 0 && st.st_size < (off_t)cap) {
        n = read(fd, owner, cap);
        if (n != st.st_size) n = -1;
    }
    close(fd);
    return (int)n;
}

static int move_copy_entry(int source, const char *name, int dest, const char *target) {
#ifdef __APPLE__
    return renameatx_np(source, name, dest, target, RENAME_EXCL);
#else
    return renameat2(source, name, dest, target, RENAME_NOREPLACE);
#endif
}

/* Move one complete folder into a private sibling directory. The checkout
 * proof and branch are checked by Blood. Never replace a previous recovery
 * or follow a link, and check the opened directory again after the rename. */
int32_t dev_keep_folder(const char *task, size_t tn, const char *key, size_t kn,
                        const char *owner, size_t on) {
    if (!local_file(".synthetic") || !tn || tn > 80 || !kn || kn > 73 ||
        task[0] == '.' || key[0] == '.' || memchr(task, '/', tn) || memchr(key, '/', kn) ||
        memchr(task, 0, tn) || memchr(key, 0, kn)) return -1;
    char lane[81], leaf[74], slot[88];
    memcpy(lane, task, tn);
    lane[tn] = 0;
    memcpy(leaf, key, kn);
    leaf[kn] = 0;
    int tasks = personal_dir(AT_FDCWD, "tasks");
    if (tasks < 0) return -1;
    int parent = personal_dir(tasks, lane);
    close(tasks);
    if (parent < 0) return -1;
    int source = openat(parent, leaf, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    int dest = -1, result = -1;
    struct stat st, before;
    if (!same_copy(source, owner, on) || fstat(source, &before) ||
        before.st_uid != getuid() || (before.st_mode & 022)) goto done;
    if (!fstatat(source, ".git", &st, AT_SYMLINK_NOFOLLOW) || errno != ENOENT) goto done;
    if (mkdirat(parent, ".left-behind", 0700) && errno != EEXIST) goto done;
    dest = personal_dir(parent, ".left-behind");
    if (dest < 0) goto done;
    for (int i = 0; i < 256; i++) {
        snprintf(slot, sizeof slot, "%.58s-%d", leaf, i);
        if (fstatat(parent, leaf, &st, AT_SYMLINK_NOFOLLOW) ||
            st.st_dev != before.st_dev || st.st_ino != before.st_ino) break;
        if (!move_copy_entry(parent, leaf, dest, slot)) {
            if (!fstatat(dest, slot, &st, AT_SYMLINK_NOFOLLOW) &&
                st.st_dev == before.st_dev && st.st_ino == before.st_ino) result = i;
            break;
        }
        if (errno != EEXIST) break;
    }
done:
    if (source >= 0) close(source);
    if (dest >= 0) close(dest);
    close(parent);
    return result;
}

static int transfer_copy(int source, int dest) {
    int scan = dup(source);
    if (scan < 0) return 0;
    DIR *dir = fdopendir(scan);
    if (!dir) { close(scan); return 0; }
    int ok = 1;
    for (size_t count = 0; ok; ) {
        errno = 0;
        struct dirent *item = readdir(dir);
        if (!item) { ok = !errno; break; }
        const char *name = item->d_name;
        if (!strcmp(name, ".") || !strcmp(name, "..")) continue;
        if (++count > 4096 || move_copy_entry(source, name, dest, name)) ok = 0;
    }
    rewinddir(dir);
    while (ok) {
        errno = 0;
        struct dirent *item = readdir(dir);
        if (!item) { ok = !errno; break; }
        if (strcmp(item->d_name, ".") && strcmp(item->d_name, "..")) ok = 0;
    }
    closedir(dir);
    return ok;
}

/* Mode 0 retires a recorded copy on restart. Mode 1 clears the held
 * directory in place. Mode 2 fills it from a separately verified checkout. */
int32_t dev_personal_copy(const char *key, size_t kn, const char *owner, size_t on,
                          const char *source, size_t sn, int32_t mode) {
    if (kn != 64 || mode < 0 || mode > 2 || !on || on >= 64) return 0;
    char leaf[65], stamp[64], slot[96];
    for (size_t i = 0; i < kn; i++)
        if (!((key[i] >= '0' && key[i] <= '9') || (key[i] >= 'a' && key[i] <= 'f'))) return 0;
    memcpy(leaf, key, kn);
    leaf[kn] = 0;
    if (copy_record(leaf, stamp, sizeof stamp) != (int)on || memcmp(owner, stamp, on)) return 0;
    int tasks = personal_dir(AT_FDCWD, "tasks");
    if (tasks < 0) return 0;
    int rooms = personal_dir(tasks, ".personal-copies");
    close(tasks);
    if (rooms < 0) return 0;
    int room = -1, parent = -1, extra = -1, ok = 0;
    struct stat st;
    if (fstatat(rooms, leaf, &st, AT_SYMLINK_NOFOLLOW)) {
        ok = !mode && errno == ENOENT;
        goto done;
    }
    if (!S_ISLNK(st.st_mode) || mode) {
        room = personal_dir(rooms, leaf);
        if (!same_copy(room, owner, on)) goto done;
    }
    if (mode == 2) {
        parent = personal_dir(AT_FDCWD, "personal-staging");
        if (parent < 0) goto done;
        extra = personal_dir(parent, leaf);
        if (!same_copy(extra, source, sn) || !transfer_copy(extra, room)) goto done;
        if (fstatat(parent, leaf, &st, AT_SYMLINK_NOFOLLOW)) goto done;
        struct stat staged;
        if (fstat(extra, &staged) || staged.st_dev != st.st_dev || staged.st_ino != st.st_ino) goto done;
        ok = !unlinkat(parent, leaf, AT_REMOVEDIR);
    } else {
        parent = personal_dir(AT_FDCWD, "personal-archive");
        if (parent < 0) goto done;
        for (int i = 0; i < 4096; i++) {
            snprintf(slot, sizeof slot, "%s-%d", leaf, i);
            if (!mkdirat(parent, slot, 0700)) {
                extra = personal_dir(parent, slot);
                break;
            }
            if (errno != EEXIST) goto done;
        }
        if (extra < 0) goto done;
        if (!mode) ok = !move_copy_entry(rooms, leaf, extra, "room");
        else ok = transfer_copy(room, extra);
    }
    if (ok && mode) {
        int check = personal_dir(rooms, leaf);
        ok = same_copy(check, owner, on);
        if (check >= 0) close(check);
    }
done:
    if (extra >= 0) close(extra);
    if (parent >= 0) close(parent);
    if (room >= 0) close(room);
    close(rooms);
    return ok;
}

static int checkout_dir(const char *path, size_t length) {
    if (length == 70 && !memcmp(path, ".page-", 6)) {
        char page[71];
        for (size_t i = 6; i < length; i++) {
            if (!((path[i] >= '0' && path[i] <= '9') || (path[i] >= 'a' && path[i] <= 'f'))) return -1;
        }
        memcpy(page, path, length);
        page[length] = 0;
        int fd = open(page, O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC | O_RDONLY);
        if (fd < 0) return -1;
        struct stat st;
        if (fstat(fd, &st) || st.st_uid != getuid() || (st.st_mode & 077)) {
            close(fd);
            return -1;
        }
        return fd;
    }
    if (length >= PATH_MAX || (length && (length < 7 || (memcmp(path, "tasks/", 6) && memcmp(path, "repos/", 6)) ||
            path[length-1] == '/' || memchr(path, 0, length)))) return -1;
    int dir = open(".", O_DIRECTORY | O_CLOEXEC | O_RDONLY);
    if (!length || dir < 0) return dir;
    int parts = !memcmp(path, "repos/", 6) ? 2 : 3;
    char buffer[PATH_MAX];
    memcpy(buffer, path, length);
    buffer[length] = 0;
    char *piece = buffer;
    for (int i = 0; i < parts; ++i) {
        char *end = strchr(piece, '/');
        if ((end != NULL) != (i + 1 < parts)) { close(dir); return -1; }
        if (end) *end = 0;
        if (!*piece || !strcmp(piece, ".") || !strcmp(piece, "..")) { close(dir); return -1; }
        int next = openat(dir, piece, O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC | O_RDONLY);
        close(dir);
        if (next < 0) return -1;
        dir = next;
        if (end) piece = end + 1;
    }
    const char *personal = "tasks/.personal-copies/";
    size_t prefix = strlen(personal);
    if (length > prefix && !memcmp(path, personal, prefix)) {
        char record[64];
        int n = copy_record(piece, record, sizeof record);
        if (n <= 0 || !same_copy(dir, record, (size_t)n)) { close(dir); return -1; }
    }
    return dir;
}

/* Puts a process in a group of its own, or this one when it is 0. The runner
 * and its new child both ask for that, so that neither has to wait for the
 * other. When they ask at the same moment macOS refuses one of them with EPERM,
 * though the group is there. So what counts is the group, not the answer. */
int dev_own_group(pid_t pid) {
    for (int i = 0; i < 200; ++i) {
        if (!setpgid(pid, pid) || getpgid(pid) == (pid ? pid : getpid())) return 1;
        nanosleep(&(struct timespec){0, 1000000}, NULL);
    }
    return 0;
}

/* Ends a child that could not become its command. The turn shows what it says
 * here. After a fork only calls that are safe in a signal handler may run. */
static void not_started(int said, const char *step, int code) {
    int why = errno, n = 0;
    char number[12], line[96] = "The command could not be started: ";
    do { number[n++] = (char)('0' + why % 10); why /= 10; } while (why && n < 11);
    size_t used = strlen(line);
    while (*step && used < 70) line[used++] = *step++;
    memcpy(line + used, " failed, error ", 15);
    used += 15;
    while (n) line[used++] = number[--n];
    line[used++] = '\n';
    if (said >= 0) (void)!write(said, line, used);
    _exit(code);
}

/* Start one prepared command in its own process group. Every pipe end closes
 * on exec except the child's three standard descriptors. */
static int launch(struct child *c, int work, char *const *argv, char *const *env) {
    int in[2], out[2];
    if (pipe_pair(in)) return 0;
    if (pipe_pair(out)) { close(in[0]); close(in[1]); return 0; }
    if (fcntl(in[1], F_SETFL, O_NONBLOCK) == -1 || fcntl(out[0], F_SETFL, O_NONBLOCK) == -1) {
        close(in[0]); close(in[1]); close(out[0]); close(out[1]); return 0;
    }
    pid_t parent = getpid();
    (void)parent;
    /* A command started for a bot runs as that bot's user. */
    uint32_t user = dev_users_acting();
    char scope[128];
    int limited = dev_limits_take(scope, sizeof scope);
    pid_t pid = fork();
    if (pid == 0) {
        if (!dev_own_group(0)) not_started(c->errors, "setpgid", 126);
#ifdef __linux__
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) _exit(126);
#endif
        signal(SIGPIPE, SIG_DFL);
        /* The runner's own ends go first, so that a runner at its limit of open
         * files still leaves room for this one. */
        close(in[1]);
        close(out[0]);
        int nullfd = open("/dev/null", O_WRONLY);
        if (dup2(in[0], 0) < 0 || dup2(out[1], 1) < 0 || dup2(c->errors < 0 ? nullfd : c->errors, 2) < 0)
            not_started(c->errors, "dup2", 126);
        close(nullfd);
        if (fchdir(work)) not_started(2, "fchdir", 126);
        if (limited && !dev_limits_enter(scope)) {
            dprintf(2, "tico-runner: this turn did not start, because systemd gave it no memory limit\n");
            _exit(126);
        }
        if (user && !dev_users_become(user)) {
            dprintf(2, "tico-runner: this turn did not start, because it could not become its bot's user\n");
            _exit(126);
        }
        dev_files_back();
        execve(argv[0], argv, env);
        not_started(2, "execve", 127);
    }
    close(in[0]); close(out[1]);
    if (pid < 0) { close(in[1]); close(out[0]); return 0; }
    setpgid(pid, pid);
    c->pid = pid;
    c->input = in[1];
    c->output = out[0];
    return 1;
}

void *dev_spawn(const char *args, size_t n, const char *cwd, size_t cn,
                const char *settings, size_t sn, const char *attempt, size_t an) {
    if (!local_file("fake-provider") || !n || n > 131072 || memchr(args, 0, n)) return NULL;
    struct child *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    char *copy = strndup(args, n);
    if (!copy) { free(c); return NULL; }
    c->lease = c->errors = -1;
    int read_lease = -1, work = -1, peers[MODEL_LANES];
    for (size_t i = 0; i < MODEL_LANES; ++i) c->lanes[i] = peers[i] = -1;
    char inherited[160];
    char exe[PATH_MAX], lease_path[] = ".turn-XXXXXX";
    char vars[8192], access[64];
    char *env[96] = {"PATH=/usr/bin:/bin", "HOME=.", "LANG=C.UTF-8", "TICO_SYNTHETIC=1", access};
    if (!an || !sn || sn >= sizeof vars || memchr(settings, 0, sn) ||
        !getcwd(exe, sizeof exe - sizeof "/fake-provider") || (work = checkout_dir(cwd, cn)) < 0) goto fail;
    strcat(exe, "/fake-provider");
    memcpy(vars, settings, sn);
    vars[sn] = 0;
    size_t count = 5;
    char *state = NULL;
    for (char *item = strtok_r(vars, "\n", &state); item; item = strtok_r(NULL, "\n", &state)) {
        if (count >= 95 || !strchr(item, '=')) goto fail;
        static const char model[] = "TICO_SYNTHETIC_MODEL=";
        int models = !strncmp(item, model, sizeof model - 1) ? item[sizeof model - 1] - '0' : 0;
        if (models || !strcmp(item, "TICO_SYNTHETIC_BROWSER=1")) {
            /* Inherited connections avoid opening a listening port. Several
             * let a model child ask several things at once. */
            if (peers[0] >= 0 || models < 0 || models > MODEL_LANES || (models && item[sizeof model])) goto fail;
            int used = snprintf(inherited, sizeof inherited, "TICO_SYNTHETIC_%s_FD=", models ? "MODEL" : "BROWSER");
            for (int i = 0; i < (models ? models : 1); ++i) {
                int pair[2];
                if (socketpair(AF_UNIX, SOCK_STREAM, 0, pair)) goto fail;
                c->lanes[i] = pair[0];
                peers[i] = pair[1];
                if (fcntl(pair[0], F_SETFD, FD_CLOEXEC) < 0 || fcntl(pair[0], F_SETFL, O_NONBLOCK) < 0) goto fail;
                used += snprintf(inherited + used, sizeof inherited - (size_t)used, i ? ",%d" : "%d", pair[1]);
            }
            item = inherited;
        }
        env[count++] = item;
    }
    c->lease = mkstemp(lease_path);
    if (c->lease < 0) goto fail;
    read_lease = open(lease_path, O_RDONLY | O_NOFOLLOW);
    struct stat a, b;
    if (unlink(lease_path) || read_lease < 0 || fstat(read_lease, &a) || fstat(c->lease, &b) ||
        a.st_dev != b.st_dev || a.st_ino != b.st_ino || a.st_nlink != 0 ||
        fcntl(c->lease, F_SETFD, FD_CLOEXEC) < 0 || dev_lease(c, attempt, an)) goto fail;
    c->tool_fd = read_lease;
    snprintf(access, sizeof access, "HUB_TOKEN=tico-file:/dev/fd/%d", read_lease);
    char *argv[256] = {exe, copy};
    size_t argc = 2;
    for (size_t i = 0; i < n; ++i) {
        if (copy[i] == '\n') {
            if (argc >= 255) goto fail;
            copy[i] = 0;
            argv[argc++] = copy + i + 1;
        }
    }
    if (!launch(c, work, argv, env)) goto fail;
    free(copy);
    close(work); close(read_lease); close_lanes(peers);
    return c;
fail:
    close_fd(&work); close_fd(&read_lease); close_fd(&c->lease);
    close_lanes(peers); close_lanes(c->lanes);
    free(copy); free(c); return NULL;
}

int32_t dev_browser_read(struct child *c, uint64_t lane, uint8_t *out, size_t cap) {
    if (lane >= MODEL_LANES || c->lanes[lane] < 0) return -1;
    ssize_t n = read(c->lanes[lane], out, cap);
    if (n < 0 && (errno == EINTR || errno == EAGAIN)) return 0;
    return n <= 0 ? -1 : (int32_t)n;
}

int32_t dev_browser_write(struct child *c, uint64_t lane, const uint8_t *bytes, size_t len) {
    if (lane >= MODEL_LANES || c->lanes[lane] < 0) return -1;
    ssize_t n = write(c->lanes[lane], bytes, len);
    if (n < 0 && (errno == EINTR || errno == EAGAIN)) return 0;
    return n < 0 ? -1 : (int32_t)n;
}

void dev_browser_done(struct child *c, uint64_t lane) { if (lane < MODEL_LANES) close_fd(&c->lanes[lane]); }

static int flush(struct child *c) {
    while (c->sent < c->length) {
        ssize_t n = write(c->input, c->pending + c->sent, c->length - c->sent);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && errno == EAGAIN) return 0;
        if (n <= 0) return -1;
        c->sent += (size_t)n;
    }
    if (c->length > 4000000) {
        free(c->pending);
        c->pending = NULL;
    }
    c->sent = c->length = 0;
    if (c->close_after_write) close_fd(&c->input);
    return 0;
}

static int32_t queue_frame(struct child *c, const char *frame, size_t n, size_t limit) {
    if (c->input == -1 || c->close_after_write) return -1;
    size_t left = c->length - c->sent;
    if (left >= limit || n >= limit - left) return -2;
    if (c->sent) {
        if (left) memmove(c->pending, c->pending + c->sent, left);
        c->length = left;
        c->sent = 0;
    }
    char *p = realloc(c->pending, c->length + n + 1);
    if (!p) return -1;
    c->pending = p;
    memcpy(p + c->length, frame, n);
    c->length += n;
    p[c->length++] = '\n';
    return flush(c);
}

int32_t dev_frame(struct child *c, const char *frame, size_t n) {
    return queue_frame(c, frame, n, 4000000) < 0 ? -1 : 0;
}

int32_t dev_turn_frame(struct child *c, const char *frame, size_t n) {
    if (!live.active) return dev_frame(c, frame, n);
    return queue_frame(c, frame, n, LIVE_PAGE_BYTES);
}

int32_t dev_read(struct child *c, uint8_t *out, size_t cap) {
    if (c->sent < c->length && flush(c)) close_fd(&c->input);
    ssize_t n = read(c->output, out, cap);
    if (n < 0 && (errno == EAGAIN || errno == EINTR)) return 0;
    return n > 0 ? (int32_t)n : -1;
}

/* The end of what a command said on its error output, when it said more since
 * the last call. -1 means nothing new. A kept command starts over for its next
 * turn. The file is cut back to that end now and then, so an endless complaint
 * cannot fill the disk. */
int64_t dev_said_wrong(struct child *c, int32_t over, uint8_t *out, size_t cap) {
    struct stat st;
    if (!c || !c->errors_file || lstat(c->errors_file, &st) || !S_ISREG(st.st_mode)) return -1;
    if (!st.st_size || (!over && st.st_size == c->told)) return -1;
    int fd = open(c->errors_file, O_RDWR | O_APPEND | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return -1;
    if (over) { (void)!ftruncate(fd, 0); c->told = 0; close(fd); return -1; }
    size_t size = (size_t)st.st_size < cap ? (size_t)st.st_size : cap;
    ssize_t n = pread(fd, out, size, st.st_size - (off_t)size);
    if (n > 0) {
        c->told = st.st_size;
        if (st.st_size > 1048576 && !ftruncate(fd, 0))
            c->told = write(fd, out, (size_t)n) == n ? (off_t)n : 0;
    }
    close(fd);
    return n > 0 ? (int64_t)n : -1;
}

/* Every variable of this process, one per line. A value with a newline is left out. */
int64_t dev_environment(uint8_t *out, size_t cap) {
    extern char **environ;
    size_t used = 0;
    for (char **v = environ; v && *v; v++) {
        size_t n = strlen(*v);
        if (memchr(*v, '\n', n)) continue;
        if (n + 1 > cap - used) return -1;
        memcpy(out + used, *v, n);
        out[used + n] = '\n';
        used += n + 1;
    }
    return (int64_t)used;
}

/* What the run loop said since it last looked, one line each. A burst that does
 * not fit keeps its first lines, which name the cause. */
static struct { size_t used; uint8_t text[65536]; } notes;
static pthread_mutex_t notes_lock = PTHREAD_MUTEX_INITIALIZER;

void dev_note_line(const uint8_t *text, size_t n) {
    if (n > 4096) n = 4096;
    pthread_mutex_lock(&notes_lock);
    if (n && n + 1 <= sizeof notes.text - notes.used) {
        for (size_t i = 0; i < n; i++) {
            uint8_t c = text[i];
            notes.text[notes.used++] = c < 32 || c == 127 ? ' ' : c;
        }
        notes.text[notes.used++] = '\n';
    }
    pthread_mutex_unlock(&notes_lock);
}

uint64_t dev_noted_size(void) {
    pthread_mutex_lock(&notes_lock);
    size_t n = notes.used;
    pthread_mutex_unlock(&notes_lock);
    return n;
}

uint64_t dev_noted(uint8_t *out, size_t cap) {
    pthread_mutex_lock(&notes_lock);
    size_t n = notes.used < cap ? notes.used : cap;
    memcpy(out, notes.text, n);
    notes.used = 0;
    pthread_mutex_unlock(&notes_lock);
    return n;
}

/* What this process's own input holds now: its size, 0 for nothing yet, or -1
 * once whoever held the other end is gone. */
int32_t dev_heard(uint8_t *out, size_t cap) {
    struct pollfd input = {.fd = 0, .events = POLLIN};
    if (poll(&input, 1, 0) <= 0) return 0;
    ssize_t n = read(0, out, cap);
    if (n < 0 && (errno == EAGAIN || errno == EINTR)) return 0;
    return n > 0 ? (int32_t)n : -1;
}

/* One bounded wait at a time. Blood names the descriptors it is ready to
 * service, each for one owner, then waits. Owner zero is everything that takes
 * a whole scheduler pass. Any other owner is one stream, which can be served
 * alone and named again. dev_watch_new forgets the lot, so a closed child or
 * dropped transfer leaves no stale descriptor behind. Only the scheduler
 * thread uses this table. Scheduled renewals belong to the timer. */
static struct pollfd *watched;
static uint64_t *watched_by;
static size_t watch_count, watch_cap;
static uint64_t watch_owner;

static void watch_fd(int fd, short events) {
    if (watch_count == watch_cap) {
        size_t cap = watch_cap ? watch_cap * 2 : 64;
        struct pollfd *more = realloc(watched, cap * sizeof *more);
        /* The time limit still bounds a wait that misses this descriptor. */
        if (!more) return;
        watched = more;
        uint64_t *owners = realloc(watched_by, cap * sizeof *owners);
        if (!owners) return;
        watched_by = owners;
        watch_cap = cap;
    }
    watched_by[watch_count] = watch_owner;
    watched[watch_count++] = (struct pollfd){.fd = fd, .events = events};
}

/* Work that waits for no descriptor. poll skips a negative number, and the
 * events it asks for say that it is ready already. */
static void watch_now(void) { watch_fd(-1, POLLIN); }

void dev_watch_new(void) { watch_count = 0; watch_owner = 0; }

/* What follows belongs to this owner, in place of what it had. */
void dev_watch_for(uint64_t owner) {
    size_t kept = 0;
    for (size_t i = 0; owner && i < watch_count; ++i) {
        if (watched_by[i] == owner) continue;
        watched[kept] = watched[i];
        watched_by[kept++] = watched_by[i];
    }
    if (owner) watch_count = kept;
    watch_owner = owner;
}

void dev_watch_child(struct child *c) {
    if (c->output >= 0) watch_fd(c->output, POLLIN);
    if (c->input >= 0 && c->sent < c->length) watch_fd(c->input, POLLOUT);
}

void dev_watch_transfer(struct transfer *t) {
    if (t->scheduled || !t->multi) return;
    long ms = -1;
    if (curl_multi_timeout(t->multi, &ms) == CURLM_OK && ms == 0) watch_now();
    fd_set in, out, err;
    int max = -1;
    FD_ZERO(&in); FD_ZERO(&out); FD_ZERO(&err);
    if (curl_multi_fdset(t->multi, &in, &out, &err, &max) != CURLM_OK) return;
    for (int fd = 0; fd <= max; ++fd) {
        short events = (short)((FD_ISSET(fd, &in) ? POLLIN : 0) | (FD_ISSET(fd, &out) ? POLLOUT : 0));
        if (events) watch_fd(fd, events);
    }
}

void dev_watch_asks(void) {
    /* A new answer ends the wait once. After that it stays unwatched until
     * its caller comes back for it. */
    for (struct ask *a = asks, *next; a; a = next) {
        next = a->next;
        if (a->result != UINT64_MAX) continue;
        ask_move(a);
        if (a->result == UINT64_MAX) dev_watch_transfer(a->t);
        else if (a->told) dev_ask_close(a);
        else watch_now();
    }
}

static int entry_ready(size_t i) { return watched[i].fd < 0 || watched[i].revents; }

/* Wait until something named is ready or the limit passes. Zero means time
 * passed, one that only streams are ready, two that a whole pass is needed.
 * A signal ends the wait too, and its pass looks at dev_stopping. */
int32_t dev_serve(uint64_t limit_us) {
    if (limit_us > 1000000) limit_us = 1000000;
    int ms = (int)((limit_us + 999) / 1000);
    for (size_t i = 0; i < watch_count; ++i) if (watched[i].fd < 0) ms = 0;
    if (poll(watched, (nfds_t)watch_count, ms) < 0) {
        /* Nothing was looked at, so no entry may still show the last answer. */
        for (size_t i = 0; i < watch_count; ++i) watched[i].revents = 0;
        return 2;
    }
    int found = 0;
    for (size_t i = 0; i < watch_count; ++i) {
        if (!entry_ready(i)) continue;
        if (!watched_by[i]) return 2;
        found = 1;
    }
    return found;
}

int32_t dev_served(uint64_t owner) {
    for (size_t i = 0; i < watch_count; ++i) if (watched_by[i] == owner && entry_ready(i)) return 1;
    return 0;
}

/* Sleep for the floor, then until a watched descriptor is ready or the limit
 * passes. The floor prevents a spin on a descriptor that stays ready.
 * Nonzero means something became ready. */
int32_t dev_wait(uint64_t floor_us, uint64_t limit_us) {
    if (limit_us > 1000000) limit_us = 1000000;
    if (floor_us > limit_us) floor_us = limit_us;
    watch_owner = 0;
    dev_watch_asks();
    if (floor_us) {
        struct timespec pause = {0, (long)floor_us * 1000};
        if (floor_us == 1000000) pause = (struct timespec){1, 0};
        nanosleep(&pause, NULL);
    }
    int ready = dev_serve(limit_us - floor_us) != 0;
    dev_watch_new();
    return ready;
}

void dev_signal(struct child *c, int32_t how) {
    if (how == 0) {
        if (c->sent < c->length) c->close_after_write = 1;
        else close_fd(&c->input);
    }
    else kill(-c->pid, how == 1 ? SIGTERM : SIGKILL);
}

/* A parked peer may exit while its helper still holds stdout open. Leave
 * the leader waitable so dev_reap owns its PID until it signals the group. */
int32_t dev_exited(struct child *c) {
    siginfo_t info = {0};
    if (!c || c->pid <= 1) return 1;
    /* A child that is no longer ours has ended. Zero would keep us waiting for good. */
    if (waitid(P_PID, (id_t)c->pid, &info, WEXITED | WNOHANG | WNOWAIT) < 0)
        return errno != EINTR;
    return info.si_pid == c->pid;
}

/* How a command that closed its input ended: its exit code, a negative signal,
 * or 1000 while it still runs. Its pipes close a moment before it counts as
 * ended, so it gets that moment. */
int64_t dev_ending(struct child *c) {
    if (!c || c->pid <= 1) return 1000;
    for (int i = 0; i < 20; ++i) {
        siginfo_t info = {0};
        if (waitid(P_PID, (id_t)c->pid, &info, WEXITED | WNOHANG | WNOWAIT) < 0 && errno != EINTR) return 1000;
        if (info.si_pid == c->pid) return info.si_code == CLD_EXITED ? info.si_status : -info.si_status;
        nanosleep(&(struct timespec){0, 5000000}, NULL);
    }
    return 1000;
}

int64_t dev_reap(struct child *c) {
    (void)dev_lease(c, "", 0);
    close_fd(&c->lease);
    if (c->lease_file) { unlink(c->lease_file); free(c->lease_file); c->lease_file = NULL; }
    if (c->errors_file) { unlink(c->errors_file); free(c->errors_file); c->errors_file = NULL; }
    close_fd(&c->input); close_fd(&c->output); close_lanes(c->lanes);
    int status = 0;
    /* The group leader remains unreaped until its descendants are stopped. */
    kill(-c->pid, SIGKILL);
    pid_t pid;
    do { pid = waitpid(c->pid, &status, 0); } while (pid < 0 && errno == EINTR);
    free(c->pending); free(c);
    if (pid < 0) return -1;
    return WIFEXITED(status) ? WEXITSTATUS(status) : -WTERMSIG(status);
}

/* Drain complete chunks without waiting for the SSE response to end. */
void *dev_stream(uint64_t port, const char *path, size_t pn, const char *cursor, size_t cn) {
    if (cn > 256) return NULL;
    for (size_t i = 0; i < cn; ++i) {
        if ((unsigned char)cursor[i] < 32 || (unsigned char)cursor[i] >= 127) return NULL;
    }
    struct transfer *t = dev_submit(port, path, pn, "", 0, "", 0);
    if (!t) return NULL;
    set_apart(t);
    char last[288];
    if (cn) snprintf(last, sizeof last, "Last-Event-ID: %.*s", (int)cn, cursor);
    if ((cn && !add_header(t, last)) || !add_header(t, "Accept: text/event-stream") ||
        curl_easy_setopt(t->easy, CURLOPT_HTTPHEADER, t->headers) ||
        curl_easy_setopt(t->easy, CURLOPT_CONNECTTIMEOUT_MS, live.active ? 10000L : 90000L) ||
        curl_easy_setopt(t->easy, CURLOPT_TIMEOUT_MS, 0L)) {
        dev_drop(t);
        return NULL;
    }
    return t;
}

/* -1 normal EOF, -2 broken body, -3 no HTTP response, otherwise negative
 * HTTP status. Deliver the buffered tail before consuming CURLMSG_DONE. */
int32_t dev_chunk(struct transfer *t, uint8_t *out, size_t cap) {
    int active = 0;
    if (curl_multi_perform(t->multi, &active) != CURLM_OK) return -2;
    long status = 0;
    if (curl_easy_getinfo(t->easy, CURLINFO_RESPONSE_CODE, &status)) return -2;
    if (status && (status < 200 || status >= 300)) return -(int32_t)status;
    if (t->reply.n > cap) return -2;
    if (!t->reply.n) {
        if (active) return 0;
        if (!status) return -3;
        int left = 0;
        CURLMsg *done = curl_multi_info_read(t->multi, &left);
        return done && done->msg == CURLMSG_DONE && done->data.result == CURLE_OK ? -1 : -2;
    }
    int32_t n = (int32_t)t->reply.n;
    memcpy(out, t->reply.p, t->reply.n);
    t->reply.n = 0;
    return n;
}

/* Execute /usr/bin/git with NUL-separated arguments and stripped environment,
 * capturing raw stdout bytes and exit status without invoking a shell.
 * Returns ((uint64_t)(code & 0xffff) << 32) | n on normal exit, or UINT64_MAX
 * on invalid arguments, spawn failure, timeout, signal termination, or overflow. */
uint64_t dev_git_capture(const char *cwd, size_t cn, const char *args_nul, size_t an,
                         uint8_t *out, size_t cap) {
    if (!cn || cn >= 4096 || !an || an > 32768 || !cap || cap > 4194304) return UINT64_MAX;
    for (size_t i = 0; i < cn; ++i) if (!cwd[i]) return UINT64_MAX;
    char dir[4096];
    memcpy(dir, cwd, cn);
    dir[cn] = '\0';
    char buf[32769];
    if (an) memcpy(buf, args_nul, an);
    buf[an] = '\0';
    char *argv[70];
    int argc = 0;
    argv[argc++] = "/usr/bin/git";
    argv[argc++] = "-c";
    argv[argc++] = "maintenance.auto=false";
    argv[argc++] = "-c";
    argv[argc++] = "gc.auto=0";
    if (an) {
        size_t start = 0;
        for (size_t i = 0; i <= an; ++i) {
            if (i == an || buf[i] == '\0') {
                if (argc >= 69) return UINT64_MAX;
                argv[argc++] = buf + start;
                start = i + 1;
            }
        }
    }
    argv[argc] = NULL;
    static char *const git_env[] = {
        "PATH=/usr/bin:/bin", "HOME=/dev/null", "LC_ALL=C",
        "GIT_CONFIG_GLOBAL=/dev/null", "GIT_CONFIG_NOSYSTEM=1", "GIT_ATTR_NOSYSTEM=1",
        "GIT_TERMINAL_PROMPT=0", "GIT_ALLOW_PROTOCOL=", "GIT_NO_REPLACE_OBJECTS=1",
        "GIT_OPTIONAL_LOCKS=0", "GIT_AUTHOR_NAME=Fixture", "GIT_COMMITTER_NAME=Fixture",
        "GIT_AUTHOR_EMAIL=fixture@example.invalid", "GIT_COMMITTER_EMAIL=fixture@example.invalid",
        NULL
    };
    int fd[2];
    uint32_t user = dev_users_acting();
    if (pipe(fd) != 0) return UINT64_MAX;
    pid_t pid = fork();
    if (pid < 0) {
        close(fd[0]);
        close(fd[1]);
        return UINT64_MAX;
    }
    if (pid == 0) {
        close(fd[0]);
        if (chdir(dir) != 0) _exit(126);
        int devnull = open("/dev/null", O_RDWR);
        if (devnull >= 0) {
            dup2(devnull, STDIN_FILENO);
            dup2(devnull, STDERR_FILENO);
            if (devnull > 2) close(devnull);
        }
        dup2(fd[1], STDOUT_FILENO);
        if (fd[1] > 2) close(fd[1]);
        if (user && !dev_users_become(user)) _exit(126);
        execve("/usr/bin/git", argv, git_env);
        _exit(127);
    }
    close(fd[1]);
    int fl = fcntl(fd[0], F_GETFL, 0);
    if (fl >= 0) fcntl(fd[0], F_SETFL, fl | O_NONBLOCK);
    size_t total = 0;
    int overflow = 0;
    uint64_t deadline = dev_elapsed_us() + 30000000ULL;
    for (;;) {
        uint64_t now = dev_elapsed_us();
        if (now >= deadline) {
            overflow = 1;
            break;
        }
        struct pollfd pfd;
        pfd.fd = fd[0];
        pfd.events = POLLIN;
        pfd.revents = 0;
        int wait_ms = (int)((deadline - now) / 1000ULL);
        if (wait_ms > 200) wait_ms = 200;
        if (wait_ms < 1) wait_ms = 1;
        int ready = poll(&pfd, 1, wait_ms);
        if (ready < 0) {
            if (errno == EINTR) continue;
            overflow = 1;
            break;
        }
        if (ready == 0) continue;
        uint8_t probe[1];
        ssize_t got = total < cap ? read(fd[0], out + total, cap - total) : read(fd[0], probe, 1);
        if (got > 0) {
            if (total >= cap) {
                overflow = 1;
                break;
            }
            total += (size_t)got;
        } else if (got == 0) {
            break;
        } else if (errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR) {
            overflow = 1;
            break;
        }
    }
    close(fd[0]);
    if (overflow) kill(pid, SIGKILL);
    int status = 0;
    pid_t waited;
    do { waited = waitpid(pid, &status, 0); } while (waited < 0 && errno == EINTR);
    if (overflow || waited != pid || !WIFEXITED(status)) return UINT64_MAX;
    uint64_t code = (uint64_t)(unsigned)(WEXITSTATUS(status) & 0xffff);
    return (code << 32) | (uint64_t)total;
}

/* ------------------------------------------------------------------------
 * Real mode. Everything below is new and serves a real registration, apart
 * from the two exports shared with the provider lane at the end. A synthetic
 * fixture never sets live.active, so its requests keep their exact form.
 * ------------------------------------------------------------------------ */

static int copy_text(char *out, size_t cap, const char *src, size_t n) {
    if (n >= cap || (n && memchr(src, 0, n))) return 0;
    if (n) memcpy(out, src, n);
    out[n] = 0;
    return 1;
}

/* A trust file must hold at least one certificate. libcurl reports a bad file
 * only when a connection fails, which reads like an outage. */
int32_t dev_ca_usable(const char *path, size_t n) {
    char name[PATH_MAX], line[256];
    if (!n || !copy_text(name, sizeof name, path, n)) return 0;
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return 0;
    struct stat st;
    FILE *file = !fstat(fd, &st) && S_ISREG(st.st_mode) ? fdopen(fd, "r") : NULL;
    if (!file) { close(fd); return 0; }
    /* This is a file availability check. The TLS backend is solely
     * responsible for parsing and validating the certificates. */
    int found = 0, body = 0;
    const char *end = NULL;
    while (fgets(line, sizeof line, file)) {
        line[strcspn(line, "\r\n")] = 0;
        if (!strcmp(line, "-----BEGIN CERTIFICATE-----")) {
            end = "-----END CERTIFICATE-----"; body = 0;
        } else if (!strcmp(line, "-----BEGIN TRUSTED CERTIFICATE-----")) {
            end = "-----END TRUSTED CERTIFICATE-----"; body = 0;
        } else if (end && !strcmp(line, end)) {
            if (body) { found = 1; break; }
            end = NULL;
        } else if (end && line[0]) body = 1;
    }
    fclose(file);
    return found;
}

/* -1 means the linked TLS backend uses the Apple trust store by
 * default. Otherwise prefer libcurl's configured CA file, if available,
 * before probing the distribution-specific Linux locations. */
int32_t dev_platform_ca(uint8_t *out, size_t cap) {
    const curl_version_info_data *info = curl_version_info(CURLVERSION_NOW);
    if (!info || !info->ssl_version) return 0;
#ifdef __APPLE__
    if (strstr(info->ssl_version, "SecureTransport") || strstr(info->ssl_version, "SecTrust")) return -1;
#endif
#if LIBCURL_VERSION_NUM >= 0x075400
    if (info->version_num < 0x075400) return 0;
    CURL *easy = curl_easy_init();
    if (!easy) return 0;
    char *file = NULL;
    size_t n = 0;
    if (!curl_easy_getinfo(easy, CURLINFO_CAINFO, &file) && file && file[0] == '/' &&
        strlen(file) <= cap && dev_ca_usable(file, strlen(file))) {
        n = strlen(file);
        memcpy(out, file, n);
    }
    curl_easy_cleanup(easy);
    return (int32_t)n;
#else
    (void)out; (void)cap;
    return 0;
#endif
}

/* Blood has already validated the origin. An empty token is for enrollment
 * alone. An empty CA keeps the trust store libcurl was built with. */
int32_t dev_live(const char *origin, size_t on, const char *token, size_t tn,
                 const char *ca, size_t cn) {
    if (!on || live.active) return 0;
    for (size_t i = 0; i < on; ++i) if (origin[i] <= 32 || origin[i] >= 127) return 0;
    for (size_t i = 0; i < tn; ++i) if (token[i] < 32 || token[i] >= 127) return 0;
    if (!copy_text(live.origin, sizeof live.origin, origin, on) ||
        !copy_text(live.token, sizeof live.token, token, tn) ||
        !copy_text(live.ca, sizeof live.ca, ca, cn)) return 0;
    live.secure = !strncmp(live.origin, "https://", 8);
    if (!live.secure && strncmp(live.origin, "http://", 7)) return 0;
    if (cn && !dev_ca_usable(ca, cn)) return 0;
    live.active = 1;
    return 1;
}

int32_t dev_live_mode(void) { return live.active; }

/* The authority of the real origin, for a WebSocket Host field. */
int32_t dev_live_host(uint8_t *out, size_t cap) {
    if (!live.active) return 0;
    const char *host = live.origin + (live.secure ? 8 : 7);
    size_t n = strlen(host);
    if (!n || n > cap) return 0;
    memcpy(out, host, n);
    return (int32_t)n;
}

static int live_key(char *out, size_t cap) {
    uint8_t raw[16];
    if (cap < 33 || dev_channel_random(raw, sizeof raw)) return 0;
    for (size_t i = 0; i < sizeof raw; ++i) snprintf(out + i * 2, 3, "%02x", raw[i]);
    return 1;
}

/* A fragment never reaches a server, so a '#' in a name must be escaped. */
static int live_url(char *out, size_t cap, const char *path, size_t pn) {
    int used = snprintf(out, cap, "%s/api/v2/", live.origin);
    if (used < 0 || (size_t)used >= cap) return 0;
    size_t n = (size_t)used;
    for (size_t i = 0; i < pn; ++i) {
        if (n + 4 > cap) return 0;
        if (path[i] == '#') { memcpy(out + n, "%23", 3); n += 3; }
        else out[n++] = path[i];
    }
    out[n] = 0;
    return 1;
}

/* "tico-file:PATH" names a file read again for every request, so a renewed
 * token applies without a restart. An empty file means no active turn. */
static int live_token(char *out, size_t cap) {
    static const char scheme[] = "tico-file:";
    if (strncmp(live.token, scheme, sizeof scheme - 1)) return copy_text(out, cap, live.token, strlen(live.token));
    int fd = open(live.token + sizeof scheme - 1, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return 0;
    struct stat st;
    ssize_t n = !fstat(fd, &st) && S_ISREG(st.st_mode) ? pread(fd, out, cap - 1, 0) : -1;
    close(fd);
    if (n <= 0 || (size_t)n == cap - 1) return 0;
    size_t from = 0, to = (size_t)n;
    while (to > from && (unsigned char)out[to-1] <= 32) --to;
    while (from < to && (unsigned char)out[from] <= 32) ++from;
    for (size_t i = from; i < to; ++i) if (out[i] < 32 || out[i] >= 127) return 0;
    memmove(out, out + from, to - from);
    out[to-from] = 0;
    return to > from;
}

/* A WebSocket upgrade goes over the registered hub's CONNECT_ONLY
 * transport, so curl's ordinary HTTP header list isn't sent. Resolve
 * registration references here too, at the moment of upgrade. */
int32_t dev_channel_authorization(uint8_t *buf, size_t cap) {
    char token[4200];
    if (!live.active || !live.token[0] || !live_token(token, sizeof token)) return 0;
    for (size_t i = 0; token[i]; ++i)
        if ((unsigned char)token[i] < 32 || (unsigned char)token[i] >= 127) return 0;
    int n = snprintf((char *)buf, cap, "Authorization: Bearer %s\r\nUser-Agent: Tico-Client/0.2.1\r\n", token);
    return n > 0 && (size_t)n < cap ? n : 0;
}

static int live_headers(struct transfer *t, const char *path, size_t pn, const char *bearer) {
    static const char stream[] = "runners/me/events?";
    int events = pn >= sizeof stream - 1 && !memcmp(path, stream, sizeof stream - 1);
    if (!events && !add_header(t, "Accept: application/json")) return 0;
    if (!bearer && !live.token[0]) return 1;
    char token[4200], header[4232];
    if (!bearer && !live_token(token, sizeof token)) return 0;
    snprintf(header, sizeof header, "Authorization: Bearer %s", bearer ? bearer : token);
    return add_header(t, header);
}

/* TLS 1.2 is the floor. Peer and host checks are always on, and no option or
 * environment variable can turn them off. */
static int live_tls(CURL *easy, const char *ca) {
#define SET(opt, val) if (curl_easy_setopt(easy, CURLOPT_##opt, val) != CURLE_OK) return 0
    if (!runner_tls(easy, ca, 1)) return 0;
    SET(USERAGENT, "Tico-Client/0.2.1");
    SET(CONNECTTIMEOUT_MS, 10000L);
    SET(TCP_KEEPALIVE, 1L);
#undef SET
    return 1;
}

/* HTTPS negotiates HTTP/2 by ALPN when this libcurl supports it, and honors
 * the operator's proxy. Plain HTTP stays on this machine or its own network,
 * so no proxy may see the token. */
static int live_options(CURL *easy) {
    if (!live_tls(easy, live.ca)) return 0;
#define SET(opt, val) if (curl_easy_setopt(easy, CURLOPT_##opt, val) != CURLE_OK) return 0
    if (live.secure) {
        const curl_version_info_data *info = curl_version_info(CURLVERSION_NOW);
        if (info && info->features & CURL_VERSION_HTTP2)
            SET(HTTP_VERSION, (long)CURL_HTTP_VERSION_2TLS);
    } else {
        SET(PROXY, "");
        SET(NOPROXY, "*");
    }
    SET(TIMEOUT_MS, 15000L);
    SET(MAXAGE_CONN, 60L);
#undef SET
    return 1;
}

/* 1 when this process now holds the lock file, 0 when another one does, -1
 * when it cannot be opened. The kernel drops the lock at exit. */
static int hold(const char *path, int *kept) {
    int fd = open(path, O_NOFOLLOW | O_CREAT | O_CLOEXEC | O_RDWR, 0600);
    if (fd < 0) return -1;
    if (!flock(fd, LOCK_EX | LOCK_NB)) { *kept = fd; return 1; }
    int held = errno == EWOULDBLOCK;
    close(fd);
    return held ? 0 : -1;
}

/* The last lock taken by dev_hold, for the one caller that gives it back. */
static int held_file = -1;

int32_t dev_hold(const char *path, size_t n) {
    char name[PATH_MAX];
    return n && copy_text(name, sizeof name, path, n) ? hold(name, &held_file) : -1;
}

void dev_let_go(void) { close_fd(&held_file); }

/* 1 while another process holds this lock file, 0 when none does. */
int32_t dev_held(const char *path, size_t n) {
    char name[PATH_MAX];
    if (!n || !copy_text(name, sizeof name, path, n)) return -1;
    int fd = open(name, O_NOFOLLOW | O_CLOEXEC | O_RDWR);
    if (fd < 0) return errno == ENOENT ? 0 : -1;
    int held = flock(fd, LOCK_EX | LOCK_NB) ? (errno == EWOULDBLOCK ? 1 : -1) : 0;
    close(fd);
    return held;
}

/* A new version on trial runs as a child of the version before it. It keeps
 * the same terminal, environment and process group, so a supervisor sees one
 * service. An ended child interrupts the wait below. */
static void noticed(int sig) { (void)sig; }

int32_t dev_trial_ready(void) {
    struct sigaction action = {0};
    action.sa_handler = noticed;
    sigemptyset(&action.sa_mask);
    return catch_signals() && !sigaction(SIGCHLD, &action, NULL);
}

int64_t dev_trial_start(const char *exe, size_t xn, const char *config, size_t cn) {
    char path[PATH_MAX], registration[PATH_MAX];
    if (!xn || !cn || !copy_text(path, sizeof path, exe, xn) || !copy_text(registration, sizeof registration, config, cn)) return -1;
    char *argv[] = {path, "--config", registration, "run", NULL};
    sigset_t both, before;
    sigemptyset(&both);
    sigaddset(&both, SIGTERM);
    sigaddset(&both, SIGINT);
    /* A stop that comes before the new program has its own handlers ends it. */
    if (sigprocmask(SIG_BLOCK, &both, &before)) return -1;
    pid_t parent = getpid();
    (void)parent;
    pid_t pid = fork();
    if (pid == 0) {
#ifdef __linux__
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) _exit(126);
#endif
        signal(SIGTERM, SIG_DFL);
        signal(SIGINT, SIG_DFL);
        signal(SIGCHLD, SIG_DFL);
        signal(SIGPIPE, SIG_DFL);
        sigprocmask(SIG_SETMASK, &before, NULL);
        dev_files_back();
        execv(path, argv);
        _exit(127);
    }
    sigprocmask(SIG_SETMASK, &before, NULL);
    return pid;
}

/* Its exit code, 128 and the signal that ended it, or -1 while it runs. */
int32_t dev_trial_wait(int64_t pid, int32_t limit_ms) {
    for (int waited = 0; ; waited = 1) {
        int status = 0;
        pid_t got = waitpid((pid_t)pid, &status, WNOHANG);
        if (got == pid) return WIFEXITED(status) ? WEXITSTATUS(status) : 128 + (WTERMSIG(status) & 127);
        if (got < 0 && errno != EINTR) return 127;
        if (waited) return -1;
        (void)poll(NULL, 0, limit_ms);
    }
}

void dev_trial_tell(int64_t pid, int32_t how) {
    if (pid > 1) kill((pid_t)pid, how == 1 ? SIGTERM : how == 2 ? SIGINT : SIGKILL);
}

/* Doctor joins an existing registration as a helper. No directory
 * creation, mode changes or lock acquisition on its starting directory. */
int32_t dev_doctor_state(const char *dir, size_t n) {
    char name[PATH_MAX];
    struct stat info;
    if (!n || dir[0] != '/' || !copy_text(name, sizeof name, dir, n)) return 0;
    int home = open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (home < 0) return 0;
    int ok = !fstat(home, &info) && info.st_uid == geteuid() && !(info.st_mode & 022) && !fchdir(home);
    close(home);
    return ok;
}

/* Enter the private state folder of one registration. 1 means this process
 * holds it, 0 means another process does, -1 means it cannot be used. The
 * lock file is the one the reference runner takes, so both exclude each other. */
int32_t dev_live_state(const char *dir, size_t n) {
    char name[PATH_MAX];
    struct stat st;
    if (!n || dir[0] != '/' || !copy_text(name, sizeof name, dir, n)) return -1;
    if (mkdir(name, 0700) && errno != EEXIST) return -1;
    int home = open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (home < 0) return -1;
    int ok = !fstat(home, &st) && st.st_uid == getuid() && !fchdir(home);
    if (!ok) {
        close(home);
        return -1;
    }
    umask(077);
    /* An update can come at any time from here on. */
    uint8_t own[PATH_MAX + 1];
    (void)dev_self_path(own, sizeof own);
    int lock;
    int held = hold("runner.lock", &lock);
    /* Only its holder may close it: another runner may have let its bots' users
     * pass through. */
    if (held == 1 && (fchmod(home, 0700) || !catch_signals())) held = -1;
    close(home);
    return held;
}

int32_t dev_arm64(void) {
#if defined(__aarch64__) || defined(__arm64__)
    return 1;
#else
    return 0;
#endif
}

int32_t dev_cwd(uint8_t *out, size_t cap) {
    if (!cap || !getcwd((char *)out, cap)) return 0;
    return (int32_t)strlen((char *)out);
}

/* The canonical name of an existing path, or 0. */
int32_t dev_real_path(const char *path, size_t n, uint8_t *out, size_t cap) {
    char name[PATH_MAX], real[PATH_MAX];
    if (!n || !copy_text(name, sizeof name, path, n) || !realpath(name, real)) return 0;
    size_t size = strlen(real);
    if (size > cap) return 0;
    memcpy(out, real, size);
    return (int32_t)size;
}

/* 1 when path names something inside folder once links in its parent are
 * resolved, 0 when it does not or its parent is missing. */
int32_t dev_within(const char *folder, size_t fn, const char *path, size_t pn) {
    char root[PATH_MAX], name[PATH_MAX], real_root[PATH_MAX], real_parent[PATH_MAX];
    if (!fn || !pn || !copy_text(root, sizeof root, folder, fn) || !copy_text(name, sizeof name, path, pn)) return 0;
    char *slash = strrchr(name, '/');
    if (!slash) return 0;
    slash[slash == name] = 0;
    if (!realpath(root, real_root) || !realpath(name, real_parent)) return 0;
    size_t n = strlen(real_root);
    return !strncmp(real_parent, real_root, n) && (!real_parent[n] || real_parent[n] == '/');
}

/* Create a file that must not exist yet, private from its first byte. */
int32_t dev_write_new(const char *path, size_t n, const uint8_t *data, size_t size) {
    char name[PATH_MAX];
    if (!n || !copy_text(name, sizeof name, path, n)) return 0;
    int fd = open(name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) return 0;
    size_t sent = 0;
    int ok = !fchmod(fd, 0600);
    while (ok && sent < size) {
        ssize_t got = write(fd, data + sent, size - sent);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) ok = 0;
        else sent += (size_t)got;
    }
    ok = ok && !fsync(fd);
    if (close(fd)) ok = 0;
    if (!ok) unlink(name);
    return ok;
}

/* The smallest limit this process's cgroup or one around it sets, or 0 for
 * none: whole CPUs from cpu.max, else bytes from memory.max. A service or a
 * container may use much less than the computer has. */
static uint64_t cgroup_limit(int cpus) {
    uint64_t least = 0;
#ifdef __linux__
    char at[PATH_MAX] = "", line[PATH_MAX], path[PATH_MAX + 64];
    FILE *own = fopen("/proc/self/cgroup", "re");
    int found = 0;
    while (own && !found && fgets(line, sizeof line, own)) {
        if (strncmp(line, "0::/", 4)) continue;
        line[strcspn(line, "\n")] = 0;
        snprintf(at, sizeof at, "%s", line + 3);
        found = 1;
    }
    if (own) fclose(own);
    while (found) {
        unsigned long long limit = 0, period = 0;
        snprintf(path, sizeof path, "/sys/fs/cgroup%s/%s", at, cpus ? "cpu.max" : "memory.max");
        FILE *file = fopen(path, "re");
        int read = file ? fscanf(file, "%llu %llu", &limit, &period) : 0;
        if (file) fclose(file);
        if (cpus && read == 2 && period) limit = limit > period ? limit / period : 1;
        else if (cpus || read < 1) limit = 0;
        if (limit && (!least || limit < least)) least = limit;
        char *parent = strrchr(at, '/');
        if (!parent) break;
        *parent = 0;
    }
#else
    (void)cpus;
#endif
    return least;
}

uint64_t dev_page_size(void) {
    long n = sysconf(_SC_PAGESIZE);
    return n > 0 ? (uint64_t)n : 4096;
}

uint64_t dev_cpus(void) {
    long n = sysconf(_SC_NPROCESSORS_ONLN);
    uint64_t cpus = n > 0 ? (uint64_t)n : 1, limit = cgroup_limit(1);
#ifdef __linux__
    cpu_set_t usable;
    if (!sched_getaffinity(0, sizeof usable, &usable) && CPU_COUNT(&usable) > 0 && (uint64_t)CPU_COUNT(&usable) < cpus)
        cpus = (uint64_t)CPU_COUNT(&usable);
#endif
    return limit && limit < cpus ? limit : cpus;
}

/* How much of this computer's memory is in use, in percent. Zero when the
 * system does not say, which is always so on macOS. */
uint64_t dev_memory_used(void) {
    unsigned long long total = 0, available = 0;
#ifdef __linux__
    FILE *file = fopen("/proc/meminfo", "re");
    char line[256];
    while (file && !(total && available) && fgets(line, sizeof line, file)) {
        (void)(sscanf(line, "MemTotal: %llu", &total) == 1 || sscanf(line, "MemAvailable: %llu", &available));
    }
    if (file) fclose(file);
#endif
    return total && available && available < total ? (total - available) * 100 / total : 0;
}

uint64_t dev_open_files(void) {
    struct rlimit most;
    return getrlimit(RLIMIT_NOFILE, &most) ? 256 : (uint64_t)most.rlim_cur;
}

uint64_t dev_memory_mb(void) {
    long pages = sysconf(_SC_PHYS_PAGES), size = sysconf(_SC_PAGESIZE);
    uint64_t bytes = pages > 0 && size > 0 ? (uint64_t)pages * (uint64_t)size : 0, limit = cgroup_limit(0);
    return (limit && (!bytes || limit < bytes) ? limit : bytes) / 1048576;
}

#ifdef __linux__
/* The number after NAME in a small file of the kernel's, or all ones. An empty
 * NAME reads a file that holds nothing else. */
static uint64_t counted(const char *path, const char *name) {
    char line[256];
    unsigned long long value = 0;
    size_t n = strlen(name);
    FILE *file = fopen(path, "re");
    int found = 0;
    while (file && !found && fgets(line, sizeof line, file))
        found = !strncmp(line, name, n) && sscanf(line + n, "%llu", &value) == 1;
    if (file) fclose(file);
    return found ? (uint64_t)value : UINT64_MAX;
}
#endif

/* The one-minute load for each core in the high half and the memory in use in
 * the low half, in tenths of a percent. All ones in a half means unknown. */
uint64_t dev_load(void) {
    double average = 0;
    uint64_t cores = dev_cpus(), total = 0, used = 0, load = UINT32_MAX, memory = UINT32_MAX;
    if (getloadavg(&average, 1) == 1 && average >= 0 && average < 1e5) load = (uint64_t)(average * 1000 / (double)cores + .5);
#ifdef __linux__
    uint64_t all = counted("/proc/meminfo", "MemTotal:"), left = counted("/proc/meminfo", "MemAvailable:");
    if (all != UINT64_MAX && left <= all) total = all * 1024, used = (all - left) * 1024;
    if (!access("/.dockerenv", F_OK)) {
        uint64_t limit = counted("/sys/fs/cgroup/memory.max", ""), now = counted("/sys/fs/cgroup/memory.current", "");
        uint64_t cache = counted("/sys/fs/cgroup/memory.stat", "inactive_file ");
        if (limit != UINT64_MAX && now != UINT64_MAX && (!total || limit < total))
            total = limit, used = cache < now ? now - cache : cache == UINT64_MAX ? now : 0;
    }
#elif defined(__APPLE__)
    vm_statistics64_data_t vm;
    mach_msg_type_number_t count = HOST_VM_INFO64_COUNT;
    uint64_t page = (uint64_t)sysconf(_SC_PAGESIZE);
    if (host_statistics64(mach_host_self(), HOST_VM_INFO64, (host_info64_t)&vm, &count) == KERN_SUCCESS) {
        uint64_t mine = vm.internal_page_count > vm.purgeable_count ? vm.internal_page_count - vm.purgeable_count : 0;
        total = (uint64_t)sysconf(_SC_PHYS_PAGES) * page;
        used = (mine + vm.wire_count + vm.compressor_page_count) * page;
    }
#endif
    if (total) memory = used >= total ? 1000 : (used * 1000 + total / 2) / total;
    return load << 32 | memory;
}

/* The text of a file the kernel writes as it is read, whose size is not known
 * before. Its length, or -1 when it cannot be read or does not fit. */
int64_t dev_host_text(const char *path, size_t pn, uint8_t *out, size_t cap) {
    char name[256];
    if (!pn || pn >= sizeof name || memchr(path, 0, pn)) return -1;
    memcpy(name, path, pn);
    name[pn] = 0;
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -1;
    size_t used = 0;
    while (used < cap) {
        ssize_t got = read(fd, out + used, cap - used);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) { close(fd); return got < 0 ? -1 : (int64_t)used; }
        used += (size_t)got;
    }
    close(fd);
    return -1;
}

/* The mark an administrator left on a computer that runs one company's bots as
 * one user. A file or folder anyone else could have written says nothing. */
#ifdef __linux__
static int root_only(const struct stat *s) { return s->st_uid == 0 && !(s->st_mode & 022); }
#endif

int64_t dev_cloud_marker(uint8_t *out, size_t cap) {
#ifdef __linux__
    struct stat folder, file;
    if (lstat("/etc/tico", &folder) || !S_ISDIR(folder.st_mode) || !root_only(&folder)) return -1;
    int fd = open("/etc/tico/cloud-machine.json", O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return -1;
    if (fstat(fd, &file) || !S_ISREG(file.st_mode) || !root_only(&file) || (uint64_t)file.st_size > cap) { close(fd); return -1; }
    size_t used = 0;
    while (used < cap) {
        ssize_t got = read(fd, out + used, cap - used);
        if (got < 0 && errno == EINTR) continue;
        if (got < 0) { close(fd); return -1; }
        if (!got) break;
        used += (size_t)got;
    }
    close(fd);
    return (int64_t)used;
#else
    (void)out;
    (void)cap;
    return -1;
#endif
}

/* The login name of the user this process runs as, or -1 without one. */
int64_t dev_login_name(uint8_t *out, size_t cap) {
    char room[4096];
    struct passwd entry, *found = NULL;
    if (getpwuid_r(geteuid(), &entry, room, sizeof room, &found) || !found || !entry.pw_name) return -1;
    size_t n = strlen(entry.pw_name);
    if (!n || n > cap) return -1;
    memcpy(out, entry.pw_name, n);
    return (int64_t)n;
}

struct download { int fd, full; uint64_t size, limit; };
static size_t save_download(void *data, size_t size, size_t count, void *ctx) {
    struct download *d = ctx;
    size_t n = size * count, sent = 0;
    if (n > d->limit - d->size) return 0;
    while (sent < n) {
        ssize_t got = write(d->fd, (char *)data + sent, n - sent);
        if (got < 0 && errno == EINTR) continue;
        if (got <= 0) { d->full = got < 0 && errno == ENOSPC; return 0; }
        sent += (size_t)got;
    }
    d->size += n;
    return n;
}

/* Fetch one public release file into a new private file. No bearer token is
 * ever sent. Release hosts redirect to storage, so redirects are followed, but
 * only to HTTPS. Plain HTTP is for a numeric loopback fixture. Returns the HTTP
 * status, -1 for a full disk, zero for any other transfer failure. */
int32_t dev_fetch(const char *url, size_t un, const char *path, size_t pn,
                  const char *ca, size_t cn, uint64_t limit) {
    char from[2048], to[PATH_MAX], trust[PATH_MAX];
    if (!un || !pn || !copy_text(from, sizeof from, url, un) || !copy_text(to, sizeof to, path, pn) ||
        !copy_text(trust, sizeof trust, ca, cn)) return 0;
    for (size_t i = 0; i < un; ++i) if (from[i] <= 32 || from[i] >= 127) return 0;
    int secure = !strncmp(from, "https://", 8);
    if (!secure && strncmp(from, "http://127.0.0.1:", 17)) return 0;
    struct download d = {.limit = limit};
    d.fd = open(to, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (d.fd < 0) return errno == ENOSPC ? -1 : 0;
    long status = 0;
    int ok = 0;
    CURL *easy = curl_easy_init();
    if (!easy) goto done;
#define SET(opt, val) if (curl_easy_setopt(easy, CURLOPT_##opt, val) != CURLE_OK) goto done
    SET(URL, from);
    if (!live_tls(easy, trust)) goto done;
#if LIBCURL_VERSION_NUM >= 0x075500
    SET(PROTOCOLS_STR, secure ? "https" : "http");
    SET(REDIR_PROTOCOLS_STR, "https");
#else
    SET(PROTOCOLS, secure ? CURLPROTO_HTTPS : CURLPROTO_HTTP);
    SET(REDIR_PROTOCOLS, CURLPROTO_HTTPS);
#endif
    if (secure) {
        SET(FOLLOWLOCATION, 1L);
        SET(MAXREDIRS, 5L);
    } else {
        SET(PROXY, "");
        SET(NOPROXY, "*");
    }
    SET(NOSIGNAL, 1L);
    SET(SOCKOPTFUNCTION, private_socket);
    SET(TIMEOUT_MS, 600000L);
    SET(LOW_SPEED_LIMIT, 1024L);
    SET(LOW_SPEED_TIME, 60L);
    SET(WRITEFUNCTION, save_download);
    SET(WRITEDATA, &d);
#undef SET
    ok = curl_easy_perform(easy) == CURLE_OK &&
         curl_easy_getinfo(easy, CURLINFO_RESPONSE_CODE, &status) == CURLE_OK;
    if (ok && fsync(d.fd)) { d.full = errno == ENOSPC; ok = 0; }
done:
    if (easy) curl_easy_cleanup(easy);
    if (close(d.fd)) { if (errno == ENOSPC) d.full = 1; ok = 0; }
    if (!ok || status != 200) unlink(to);
    return ok ? (int32_t)status : (d.full ? -1 : 0);
}

/* Make a verified staged download runnable. */
int32_t dev_seal(const char *path, size_t n) {
    char name[PATH_MAX];
    struct stat st;
    if (!n || !copy_text(name, sizeof name, path, n)) return 0;
    int fd = open(name, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return 0;
    int ok = !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_uid == getuid() && st.st_nlink == 1 &&
             st.st_size > 0 && !fchmod(fd, 0755) && !fsync(fd);
    close(fd);
    return ok;
}

/* Replace an installed binary with one rename, so the path always names a
 * complete file. The old one stays beside it for a rollback. Rolling back is
 * the same operation with the kept file as the source. */
int32_t dev_swap(const char *staged, size_t sn, const char *installed, size_t in) {
    char from[PATH_MAX], to[PATH_MAX], keep[PATH_MAX + 16], old[PATH_MAX + 16], parent[PATH_MAX];
    struct stat st;
    if (!sn || !in || staged[0] != '/' || installed[0] != '/' ||
        !copy_text(from, sizeof from, staged, sn) || !copy_text(to, sizeof to, installed, in)) return 0;
    if (lstat(from, &st) || !S_ISREG(st.st_mode) || st.st_uid != getuid()) return 0;
    int present = !lstat(to, &st);
    if ((!present && errno != ENOENT) || (present && (!S_ISREG(st.st_mode) || st.st_uid != getuid()))) return 0;
    snprintf(keep, sizeof keep, "%s.previous", to);
    snprintf(old, sizeof old, "%s.replaced", to);
    if (unlink(old) && errno != ENOENT) return 0;
    if (present && link(to, old)) return 0;
    if (rename(from, to)) {
        if (present) unlink(old);
        return 0;
    }
    /* The new binary is in place. A failure to keep the old one is not a
     * failed update, and the hard link is still there under its own name. */
    if (present) (void)rename(old, keep);
    memcpy(parent, to, in + 1);
    char *slash = strrchr(parent, '/');
    slash[slash == parent] = 0;
    int dir = open(parent, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dir >= 0) { (void)fsync(dir); close(dir); }
    return 1;
}

/* Shared with the provider lane: 1 when the runner home is a synthetic
 * fixture. An unreadable marker counts as present, so it cannot enable real
 * commands. The home is the working directory in both modes. */
int32_t dev_is_synthetic(void) {
    struct stat st;
    return !lstat(".synthetic", &st) || errno != ENOENT;
}

/* Shared with the provider lane: one variable of the operator's environment.
 * -1 means unset, too long or unusable as one line. A fixture sees none. */
int64_t dev_host_env(const char *name, size_t n, uint8_t *out, size_t cap) {
    char key[256];
    if (dev_is_synthetic() || !n || !copy_text(key, sizeof key, name, n) || strchr(key, '=')) return -1;
    const char *value = getenv(key);
    if (!value || strchr(value, '\n')) return -1;
    size_t size = strlen(value);
    if (size > cap) return -1;
    memcpy(out, value, size);
    return (int64_t)size;
}

/* Turn this process into another command, for a sign-in a person does in
 * their own terminal. Each setting is one line: NAME=VALUE sets a variable and
 * NAME alone removes it. Returns only when the command could not start. */
int32_t dev_become(const char *exe, size_t xn, const char *args, size_t n, const char *settings, size_t sn) {
    enum { WORDS = 32 };
    char path[PATH_MAX], words[4096], vars[16384], *argv[WORDS];
    if (dev_is_synthetic() || !xn || exe[0] != '/' || !copy_text(path, sizeof path, exe, xn) ||
        !copy_text(words, sizeof words, args, n) || !copy_text(vars, sizeof vars, settings, sn)) return 0;
    size_t argc = 0;
    argv[argc++] = path;
    for (char *word = n ? words : NULL; word; ) {
        if (argc >= WORDS - 1) return 0;
        argv[argc++] = word;
        word = strchr(word, '\n');
        if (word) *word++ = 0;
    }
    argv[argc] = NULL;
    for (char *item = sn ? vars : NULL; item; ) {
        char *next = strchr(item, '\n');
        if (next) *next++ = 0;
        char *value = strchr(item, '=');
        if (value) *value++ = 0;
        if (value ? setenv(item, value, 1) : unsetenv(item)) return 0;
        item = next;
    }
    dev_files_back();
    execv(path, argv);
    return 0;
}

/* A file for a command's error output. A pipe would have to be emptied all the
 * time, and a full one would stop the command. It goes with the command, and
 * the next start removes those of a runner that was killed. */
static void errors_open(struct child *c) {
    char state[PATH_MAX], path[PATH_MAX + 32];
    if (!getcwd(state, sizeof state)) return;
    snprintf(path, sizeof path, "%s/.said-XXXXXX", state);
    c->errors = mkstemp(path);
    if (c->errors < 0) return;
    c->errors_file = strdup(path);
    if (c->errors_file && fcntl(c->errors, F_SETFD, FD_CLOEXEC) >= 0 && fcntl(c->errors, F_SETFL, O_APPEND) >= 0) return;
    unlink(path);
    free(c->errors_file);
    c->errors_file = NULL;
    close_fd(&c->errors);
}

/* Shared with the provider lane: start a real provider command. The result is
 * the same struct child as dev_spawn's, for the same frame, read, lease,
 * signal, wait and reap calls. The caller supplies the whole environment. The
 * only addition is HUB_TOKEN, which names the lease descriptor, and only when
 * the caller did not set it. A synthetic home can never start a real command. */
void *dev_spawn_at(const char *exe, size_t xn, const char *args, size_t n,
                   const char *cwd, size_t cn, const char *settings, size_t sn,
                   const char *marker, size_t mn) {
    enum { WORDS = 256, VARS = 512 };
    char path[PATH_MAX], home[PATH_MAX], state[PATH_MAX], lease_path[PATH_MAX + 32], access_token[PATH_MAX + 64];
    char *words = NULL, *vars = NULL, *argv[WORDS], *env[VARS];
    int work = -1;
    if (dev_is_synthetic() || !xn || exe[0] != '/' || !cn || cwd[0] != '/' ||
        n > 131072 || sn > 262144 || (n && memchr(args, 0, n)) || (sn && memchr(settings, 0, sn)) ||
        !copy_text(path, sizeof path, exe, xn) || !copy_text(home, sizeof home, cwd, cn)) return NULL;
    struct stat a;
    if (stat(path, &a) || !S_ISREG(a.st_mode) || access(path, X_OK)) return NULL;
#ifdef __linux__
    /* access() asks for the runner's own rights, whoever it works for. */
    if (dev_users_acting() && syscall(SYS_faccessat2, AT_FDCWD, path, X_OK, AT_EACCESS) && errno != ENOSYS) return NULL;
#endif
    /* With users for the bots, a command for a turn needs its bot's, and the
     * runner's own commands stay out of what a bot can change. */
    if (dev_users_on() && (dev_users_acting() == NO_USER || (!dev_users_acting() &&
        (mn || stat(home, &a) || dev_users_foreign(a.st_uid))))) return NULL;
    struct child *c = calloc(1, sizeof *c);
    if (!c) return NULL;
    c->lease = c->input = c->output = c->tool_fd = c->errors = -1;
    for (size_t i = 0; i < MODEL_LANES; ++i) c->lanes[i] = -1;
    words = malloc(n + 1);
    vars = malloc(sn + 1);
    work = open(home, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (!words || !vars || work < 0 || !copy_text(words, n + 1, args, n) || !copy_text(vars, sn + 1, settings, sn)) goto fail;

    size_t argc = 0, count = 0;
    argv[argc++] = path;
    /* An empty line is an empty argument. No text at all is no arguments. */
    for (char *word = n ? words : NULL; word; ) {
        if (argc >= WORDS - 1) goto fail;
        argv[argc++] = word;
        word = strchr(word, '\n');
        if (word) *word++ = 0;
    }
    argv[argc] = NULL;
    int token = 0;
    for (char *item = sn ? vars : NULL; item; ) {
        char *next = strchr(item, '\n');
        if (next) *next++ = 0;
        if (*item) {
            size_t name = strcspn(item, "=");
            if (!name || item[name] != '=' || (item[0] >= '0' && item[0] <= '9') || count >= VARS - 2) goto fail;
            for (size_t i = 0; i < name; ++i)
                if (!((item[i] >= 'a' && item[i] <= 'z') || (item[i] >= 'A' && item[i] <= 'Z') ||
                      (item[i] >= '0' && item[i] <= '9') || item[i] == '_')) goto fail;
            if (name == 9 && !memcmp(item, "HUB_TOKEN", 9)) token = 1;
            env[count++] = item;
        }
        item = next;
    }

    if (mn > 0) {
        if (!getcwd(state, sizeof state)) goto fail;
        int used = snprintf(lease_path, sizeof lease_path, "%s/.turn-XXXXXX", state);
        if (used <= 0 || (size_t)used >= sizeof lease_path) goto fail;
        c->lease = mkstemp(lease_path);
        if (c->lease < 0) goto fail;
        c->lease_file = strdup(lease_path);
        if (!c->lease_file || fchmod(c->lease, 0600) || fcntl(c->lease, F_SETFD, FD_CLOEXEC) < 0 ||
            dev_lease(c, marker, mn)) goto fail;
        if (!token) {
            int len = snprintf(access_token, sizeof access_token, "HUB_TOKEN=tico-file:%s", lease_path);
            if (len <= 0 || (size_t)len >= sizeof access_token) goto fail;
            env[count++] = access_token;
        }
    }
    env[count] = NULL;
    /* Without the file the command runs as before and its errors are lost. */
    if (mn > 0) errors_open(c);
    if (!launch(c, work, argv, env)) goto fail;
    close_fd(&c->errors);
    free(words); free(vars);
    close(work);
    return c;
fail:
    close_fd(&work); close_fd(&c->lease); close_fd(&c->errors);
    if (c->lease_file) { unlink(c->lease_file); free(c->lease_file); }
    if (c->errors_file) { unlink(c->errors_file); free(c->errors_file); }
    free(words); free(vars); free(c);
    return NULL;
}

/* Commands that a turn left running. The runner looks for them once, when it
 * ends the turn that waits for them, and from then on knows each by its number
 * and its start, since a number alone may come to mean another process. */
struct process { int64_t pid, parent, group, start; int under; };

#ifdef __linux__
static int process_read(int64_t pid, struct process *p) {
    char path[64], text[1024];
    snprintf(path, sizeof path, "/proc/%lld/stat", (long long)pid);
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0) return 0;
    ssize_t n;
    do { n = read(fd, text, sizeof text - 1); } while (n < 0 && errno == EINTR);
    close(fd);
    if (n <= 0) return 0;
    text[n] = 0;
    /* A name may hold spaces and parentheses, so the numbers start at the last. */
    char *at = strrchr(text, ')'), state;
    long long parent, group;
    unsigned long long start;
    if (!at || sscanf(at + 1, " %c %lld %lld %*s %*s %*s %*s %*s %*s %*s %*s %*s %*s %*s %*s %*s %*s %*s %*s %llu",
                      &state, &parent, &group, &start) != 4 || state == 'Z' || state == 'X') return 0;
    *p = (struct process){.pid = pid, .parent = parent, .group = group, .start = (int64_t)start};
    return 1;
}

static void process_output(int64_t pid, char *out, size_t cap) {
    char path[64];
    snprintf(path, sizeof path, "/proc/%lld/fd/1", (long long)pid);
    ssize_t n = readlink(path, out, cap - 1);
    out[n > 0 ? n : 0] = 0;
}
#elif defined(__APPLE__)
static int process_read(int64_t pid, struct process *p) {
    struct proc_bsdinfo info;
    if (proc_pidinfo((int)pid, PROC_PIDTBSDINFO, 0, &info, sizeof info) != (int)sizeof info || info.pbi_status == SZOMB) return 0;
    *p = (struct process){.pid = pid, .parent = info.pbi_ppid, .group = info.pbi_pgid,
                          .start = (int64_t)(info.pbi_start_tvsec * 1000000 + info.pbi_start_tvusec)};
    return 1;
}

static void process_output(int64_t pid, char *out, size_t cap) {
    struct vnode_fdinfowithpath info;
    out[0] = 0;
    if (proc_pidfdinfo((int)pid, 1, PROC_PIDFDVNODEPATHINFO, &info, sizeof info) == (int)sizeof info)
        snprintf(out, cap, "%s", info.pvip.vip_path);
}
#endif

/* "pid parent group start file", the file being where its output goes. */
static size_t process_line(const struct process *p, char *out, size_t cap) {
    char file[PATH_MAX];
    process_output(p->pid, file, sizeof file);
    if (strpbrk(file, "\r\n")) file[0] = 0;
    int n = snprintf(out, cap, "%lld %lld %lld %lld %s\n", (long long)p->pid, (long long)p->parent, (long long)p->group,
                     (long long)p->start, file);
    return n > 0 && (size_t)n < cap ? (size_t)n : 0;
}

int64_t dev_child_pid(struct child *c) { return c ? c->pid : 0; }

/* Stop this child where it is, or let it go on. It is ours and not reaped, so
 * the number is still its own. */
void dev_freeze(struct child *c, int32_t on) {
    if (c && c->pid > 1) (void)kill(c->pid, on ? SIGSTOP : SIGCONT);
}

/* One process, or nothing when it has ended. */
int64_t dev_process(int64_t pid, uint8_t *out, size_t cap) {
    struct process p;
    if (pid <= 1 || !process_read(pid, &p)) return 0;
    return (int64_t)process_line(&p, (char *)out, cap);
}

/* Every process under this one, without itself. -1 when that cannot be told. */
int64_t dev_family(int64_t root, uint8_t *out, size_t cap) {
    size_t room = 1024, count = 0, used = 0;
    struct process *all = malloc(room * sizeof *all);
    if (!all || root <= 1) { free(all); return -1; }
#ifdef __linux__
    DIR *dir = opendir("/proc");
    if (!dir) { free(all); return -1; }
    for (struct dirent *entry; (entry = readdir(dir));) {
        char *end;
        int64_t pid = strtoll(entry->d_name, &end, 10);
        if (*end || pid <= 1) continue;
#else
    int size = proc_listpids(PROC_ALL_PIDS, 0, NULL, 0);
    int *pids = size > 0 ? malloc((size_t)size * 2) : NULL;
    if (!pids) { free(all); return -1; }
    size = proc_listpids(PROC_ALL_PIDS, 0, pids, size * 2);
    for (int i = 0; i < size / (int)sizeof *pids; ++i) {
        int64_t pid = pids[i];
#endif
        if (count == room) {
            struct process *more = realloc(all, room * 2 * sizeof *all);
            if (!more) { count = 0; break; }
            all = more;
            room *= 2;
        }
        if (process_read(pid, &all[count])) ++count;
    }
#ifdef __linux__
    closedir(dir);
#else
    free(pids);
#endif
    for (int grew = 1; grew;) {
        grew = 0;
        for (size_t i = 0; i < count; ++i) {
            if (all[i].under || all[i].pid == root) continue;
            int mine = all[i].parent == root;
            for (size_t k = 0; k < count && !mine; ++k) mine = all[k].under && all[k].pid == all[i].parent;
            if (mine) all[i].under = grew = 1;
        }
    }
    for (size_t i = 0; i < count; ++i) {
        if (!all[i].under) continue;
        size_t n = process_line(&all[i], (char *)out + used, cap - used);
        if (!n) { free(all); return -1; }
        used += n;
    }
    free(all);
    return (int64_t)used;
}

/* End one process, and its group when it leads one. */
int32_t dev_process_end(int64_t pid, int64_t start) {
    struct process p;
    if (pid <= 1 || pid == getpid() || !process_read(pid, &p) || p.start != start) return 0;
    if (p.group == pid) (void)kill(-(pid_t)pid, SIGKILL);
    return kill((pid_t)pid, SIGKILL) == 0;
}

/* While this is on, a process that loses its parent becomes this runner's, and
 * then its exit code can be read. Only Linux can do it. */
void dev_adopt(int32_t on) {
#ifdef __linux__
    (void)prctl(PR_SET_CHILD_SUBREAPER, on ? 1L : 0L, 0L, 0L, 0L);
#else
    (void)on;
#endif
}

/* The exit code of an adopted process, minus the signal for a killed one. 1000
 * while it runs, 1001 when it is not this runner's to ask about. */
int32_t dev_adopted(int64_t pid) {
    int status = 0;
    pid_t got;
    do { got = pid > 1 ? waitpid((pid_t)pid, &status, WNOHANG) : -1; } while (got < 0 && errno == EINTR);
    if (got < 0) return 1001;
    if (!got) return 1000;
    return WIFEXITED(status) ? WEXITSTATUS(status) : -WTERMSIG(status);
}

/* A whole file that somebody else may have put there. Nothing but a plain file
 * is read: a pipe, or a file that its owner holds a lease on, would keep the
 * caller waiting for as long as that owner likes. The size of the file, whose
 * text is in `out` when it fits there. */
int64_t dev_plain_text(const char *path, size_t pn, uint8_t *out, size_t cap) {
    char name[PATH_MAX];
    struct stat info;
    if (!pn || pn >= sizeof name || memchr(path, 0, pn)) return -1;
    memcpy(name, path, pn);
    name[pn] = 0;
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NONBLOCK);
    if (fd < 0) return -1;
    size_t used = 0;
    int64_t size = -1;
    if (!fstat(fd, &info) && S_ISREG(info.st_mode)) {
        size = info.st_size;
        while ((uint64_t)size <= cap && used < cap) {
            ssize_t got = read(fd, out + used, cap - used);
            if (got < 0 && errno == EINTR) continue;
            if (got < 0) { close(fd); return -1; }
            if (!got) break;
            used += (size_t)got;
        }
        if ((uint64_t)size <= cap) size = (int64_t)used;
    }
    close(fd);
    return size;
}

/* The end of a file that somebody else writes. */
int64_t dev_tail(const char *path, size_t pn, uint8_t *out, size_t cap) {
    char name[PATH_MAX];
    if (!pn || pn >= sizeof name || memchr(path, 0, pn)) return -1;
    memcpy(name, path, pn);
    name[pn] = 0;
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return -1;
    struct stat info;
    ssize_t n = -1;
    if (!fstat(fd, &info) && S_ISREG(info.st_mode)) {
        off_t from = info.st_size > (off_t)cap ? info.st_size - (off_t)cap : 0;
        do { n = pread(fd, out, cap, from); } while (n < 0 && errno == EINTR);
    }
    close(fd);
    return n;
}
