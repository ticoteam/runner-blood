/* POSIX and libcurl bindings for the live browser and relay program
 * (runner.live.main). Every descriptor here is close-on-exec, nonblocking for
 * its caller and owned by one handle. Policy lives in Blood, with one
 * exception: the address a connection really dials is checked here, inside the
 * socket callback, because no later moment sees the resolved address before
 * the connection exists.
 *
 * read/write: n > 0 moved n bytes, 0 would block, -1 ended, -2 failed. */
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include <arpa/inet.h>
#include <curl/curl.h>
#include "../tls_policy.h"
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <limits.h>
#include <net/if.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif
#ifdef __linux__
#include <sys/prctl.h>
#include <sys/random.h>
#endif

void dev_files_back(void); /* src/host.c */
int dev_own_group(pid_t pid); /* src/host.c */

enum { STDIO, LISTENER, SOCKET, UPSTREAM, CHILD, HOLD };
enum { TAIL = 4096, RECORD = 16384 };

struct live {
    int kind;
    int in, out, err;       /* read side, write side, child stderr */
    int want_read, want_write; /* the last call on that side would have blocked */
    int state;              /* 0 connecting, 1 open, -1 failed */
    int why;                /* 1 address refused, 2 unreachable, 3 TLS */
    int browser_exit;       /* 1 while IPv4 is unknown, 2 when known */
    int self;               /* 1 for loopback, 2 for the registered Docker service */
    pid_t pid;
    int reaped;
    CURL *easy;
    CURLM *multi;
    char *deny;             /* further refused addresses, one per line */
    int tls;                /* upstream: https */
    uint8_t *record;        /* upstream: bytes the last send could not place */
    size_t record_len;
    uint8_t *tail;
    size_t tail_len;
    struct live *next;
};

static struct live *all;
static volatile sig_atomic_t live_stop;
static void on_stop(int sig) { (void)sig; live_stop = 1; }

int32_t dev_live_prepare(void) {
    umask(077);
    signal(SIGPIPE, SIG_IGN);
    /* Ignored by some parents. The exit codes of our children need it. */
    signal(SIGCHLD, SIG_DFL);
    struct sigaction action;
    memset(&action, 0, sizeof action);
    action.sa_handler = on_stop;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM, &action, NULL) || sigaction(SIGINT, &action, NULL)) return 0;
    return curl_global_init(CURL_GLOBAL_DEFAULT) == CURLE_OK;
}

int32_t dev_live_stopping(void) { return live_stop; }

uint64_t dev_live_now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_MONOTONIC, &t)) return 0;
    return (uint64_t)t.tv_sec * 1000 + (uint64_t)t.tv_nsec / 1000000;
}

int32_t dev_live_random(uint8_t *out, size_t n) {
    if (!n || n > 256) return -1;
#ifdef __APPLE__
    arc4random_buf(out, n);
    return 0;
#else
    return getrandom(out, n, 0) == (ssize_t)n ? 0 : -1;
#endif
}

int32_t dev_live_darwin(void) {
#ifdef __APPLE__
    return 1;
#else
    return 0;
#endif
}

uint64_t dev_live_uid(void) { return (uint64_t)getuid(); }

static int terminated(const char *src, size_t n, char *out, size_t cap) {
    if (!n || n >= cap || memchr(src, 0, n)) return 0;
    memcpy(out, src, n);
    out[n] = 0;
    return 1;
}

static struct live *track(int kind) {
    struct live *h = calloc(1, sizeof *h);
    if (!h) return NULL;
    h->kind = kind;
    h->in = h->out = h->err = -1;
    h->state = 1;
    h->next = all;
    all = h;
    return h;
}

static void untrack(struct live *h) {
    for (struct live **p = &all; *p; p = &(*p)->next)
        if (*p == h) { *p = h->next; break; }
    free(h->deny);
    free(h->tail);
    free(h->record);
    free(h);
}

static int nonblocking(int fd) {
    int flags = fcntl(fd, F_GETFL);
    return flags >= 0 && !fcntl(fd, F_SETFL, flags | O_NONBLOCK) && !fcntl(fd, F_SETFD, FD_CLOEXEC);
}

/* ---- addresses ---------------------------------------------------------- */

static int in4(uint32_t a, uint32_t net, int bits) {
    uint32_t mask = bits ? UINT32_MAX << (32 - bits) : 0;
    return (a & mask) == (net & mask);
}

#define IP4(a, b, c, d) ((uint32_t)(a) << 24 | (uint32_t)(b) << 16 | (uint32_t)(c) << 8 | (uint32_t)(d))

static int public4(uint32_t a) {
    static const struct { uint32_t net; int bits; } refused[] = {
        {IP4(0, 0, 0, 0), 8}, {IP4(10, 0, 0, 0), 8}, {IP4(100, 64, 0, 0), 10},
        {IP4(127, 0, 0, 0), 8}, {IP4(169, 254, 0, 0), 16}, {IP4(172, 16, 0, 0), 12},
        {IP4(192, 0, 0, 0), 24}, {IP4(192, 0, 2, 0), 24}, {IP4(192, 88, 99, 0), 24},
        {IP4(192, 168, 0, 0), 16}, {IP4(198, 18, 0, 0), 15}, {IP4(198, 51, 100, 0), 24},
        {IP4(203, 0, 113, 0), 24}, {IP4(224, 0, 0, 0), 4}, {IP4(240, 0, 0, 0), 4},
        /* A cloud host service that answers on an otherwise public address. */
        {IP4(168, 63, 129, 16), 32},
    };
    for (size_t i = 0; i < sizeof refused / sizeof *refused; ++i)
        if (in4(a, refused[i].net, refused[i].bits)) return 0;
    return 1;
}

static int in6(const uint8_t *a, const uint8_t *net, int bits) {
    int whole = bits / 8, rest = bits % 8;
    if (memcmp(a, net, (size_t)whole)) return 0;
    if (!rest) return 1;
    uint8_t mask = (uint8_t)(0xff << (8 - rest));
    return (a[whole] & mask) == (net[whole] & mask);
}

static uint32_t carried(const uint8_t *p) { return IP4(p[0], p[1], p[2], p[3]); }

static int public6(const uint8_t *a) {
    static const uint8_t mapped[16] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff};
    static const uint8_t nat64[16] = {0x00, 0x64, 0xff, 0x9b};
    static const uint8_t six_to_four[16] = {0x20, 0x02};
    static const uint8_t global[16] = {0x20};
    static const struct { uint8_t net[16]; int bits; } refused[] = {
        {{0x20, 0x01}, 23},                   /* protocol assignments, Teredo */
        {{0x20, 0x01, 0x0d, 0xb8}, 32},
        {{0x3f, 0xff}, 20},
    };
    if (in6(a, mapped, 96)) return public4(carried(a + 12));
    if (in6(a, nat64, 96)) return public4(carried(a + 12));
    if (in6(a, six_to_four, 16)) return public4(carried(a + 2));
    if (!in6(a, global, 3)) return 0;
    for (size_t i = 0; i < sizeof refused / sizeof *refused; ++i)
        if (in6(a, refused[i].net, refused[i].bits)) return 0;
    return 1;
}

/* One address as its 4 or 16 network bytes, with a mapped IPv4 unwrapped. */
struct address { uint8_t b[16]; size_t n; };

static int plain(const struct sockaddr *sa, struct address *out) {
    if (sa->sa_family == AF_INET) {
        memcpy(out->b, &((const struct sockaddr_in *)(const void *)sa)->sin_addr, 4);
        out->n = 4;
        return 1;
    }
    if (sa->sa_family != AF_INET6) return 0;
    const uint8_t *b = ((const struct sockaddr_in6 *)(const void *)sa)->sin6_addr.s6_addr;
    static const uint8_t mapped[12] = {0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xff, 0xff};
    if (!memcmp(b, mapped, 12)) { memcpy(out->b, b + 12, 4); out->n = 4; }
    else { memcpy(out->b, b, 16); out->n = 16; }
    return 1;
}

static int parsed(const char *text, struct address *out) {
    struct sockaddr_in6 six;
    memset(&six, 0, sizeof six);
    if (inet_pton(AF_INET, text, out->b) == 1) { out->n = 4; return 1; }
    if (inet_pton(AF_INET6, text, &six.sin6_addr) != 1) return 0;
    six.sin6_family = AF_INET6;
    return plain((const struct sockaddr *)(const void *)&six, out);
}

static int loopback(const struct address *a) {
    static const uint8_t one[16] = {[15] = 1};
    return a->n == 4 ? a->b[0] == 127 : !memcmp(a->b, one, 16);
}

/* This computer's own addresses, and every network it is attached to. */
static int nearby(const struct address *a) {
    struct ifaddrs *list = NULL;
    if (getifaddrs(&list)) return -1;
    int found = 0;
    for (struct ifaddrs *i = list; i && !found; i = i->ifa_next) {
        struct address own, mask;
        if (!i->ifa_addr || !plain(i->ifa_addr, &own) || own.n != a->n) continue;
        if (!memcmp(own.b, a->b, a->n)) { found = 1; break; }
        if (!i->ifa_netmask || i->ifa_netmask->sa_family != i->ifa_addr->sa_family ||
            !plain(i->ifa_netmask, &mask) || mask.n != a->n || !mask.b[0]) continue;
        size_t k = 0;
        while (k < a->n && (own.b[k] & mask.b[k]) == (a->b[k] & mask.b[k])) ++k;
        found = k == a->n;
    }
    freeifaddrs(list);
    return found;
}

static int denied(const struct address *a, const char *list) {
    while (list && *list) {
        size_t n = strcspn(list, "\n");
        char text[INET6_ADDRSTRLEN + 1];
        struct address other;
        /* An unreadable entry refuses everything instead of being skipped. */
        if (!terminated(list, n, text, sizeof text) || !parsed(text, &other)) return 1;
        if (other.n == a->n && !memcmp(other.b, a->b, a->n)) return 1;
        list += n;
        if (*list == '\n') ++list;
    }
    return 0;
}

static int permitted(const struct address *a, int self, const char *deny) {
    if (self == 2) {
        /* An HTTP service registered by name must resolve on the private
         * Docker network. Never use a public or link-local result. */
        const uint8_t *b = a->b;
        int local = a->n == 4 ? b[0] == 10 || (b[0] == 172 && (b[1] & 240) == 16) ||
                                (b[0] == 192 && b[1] == 168) : (b[0] & 254) == 252;
        return local && nearby(a) == 1 && !denied(a, deny);
    }
    if (self) return loopback(a);
    int open = a->n == 4 ? public4(carried(a->b)) : public6(a->b);
    return open && !nearby(a) && !denied(a, deny);
}

/* 1 when a connection to this address may be made, 0 when not, -1 when the
 * text is no address. `self` asks for the loopback rule. */
int32_t dev_live_address(const char *text, size_t n, int32_t self) {
    char name[INET6_ADDRSTRLEN + 1];
    struct address a;
    if (!terminated(text, n, name, sizeof name) || !parsed(name, &a)) return -1;
    return permitted(&a, self, NULL);
}

/* ---- sockets ------------------------------------------------------------ */

static struct live *own_socket(int fd, int kind) {
    int one = 1;
    if (!nonblocking(fd)) { close(fd); return NULL; }
#ifdef SO_NOSIGPIPE
    setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof one);
#endif
    if (kind == SOCKET) setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof one);
    struct live *h = track(kind);
    if (!h) { close(fd); return NULL; }
    h->in = h->out = fd;
    return h;
}

static struct sockaddr_in local(uint64_t port) {
    struct sockaddr_in at;
    memset(&at, 0, sizeof at);
    at.sin_family = AF_INET;
    at.sin_port = htons((uint16_t)port);
    at.sin_addr.s_addr = htonl(INADDR_LOOPBACK);
    return at;
}

/* A port of the system's choice, or the one a relay that stopped had. */
void *dev_live_listen(uint64_t port) {
    if (port > 65535) return NULL;
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return NULL;
    struct sockaddr_in at = local(port);
    /* Linux requires reuse on both the original listener (even when
     * the kernel chooses its port) and a replacement after TIME_WAIT. */
    int again = 1;
    if (setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &again, sizeof again)) { close(fd); return NULL; }
    if (bind(fd, (struct sockaddr *)(void *)&at, sizeof at) || listen(fd, 128)) { close(fd); return NULL; }
    return own_socket(fd, LISTENER);
}

uint64_t dev_live_port(struct live *h) {
    struct sockaddr_in at;
    socklen_t n = sizeof at;
    if (h->kind != LISTENER || getsockname(h->in, (struct sockaddr *)(void *)&at, &n)) return 0;
    return ntohs(at.sin_port);
}

void *dev_live_accept(struct live *h) {
    if (h->kind != LISTENER) return NULL;
    int fd = accept(h->in, NULL, NULL);
    if (fd < 0) {
        /* Without a free descriptor the caller stays in the queue and poll()
         * reports it at once, so only the time limit of the wait may wake us. */
        h->want_read = errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR || errno == ECONNABORTED;
        return NULL;
    }
    return own_socket(fd, SOCKET);
}

/* A DevTools endpoint: numeric loopback only, whatever a file or reply said. */
void *dev_live_dial(uint64_t port) {
    if (!port || port > 65535) return NULL;
    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) return NULL;
    struct live *h = own_socket(fd, SOCKET);
    if (!h) return NULL;
    struct sockaddr_in at = local(port);
    if (connect(fd, (struct sockaddr *)(void *)&at, sizeof at)) {
        h->state = errno == EINPROGRESS || errno == EINTR ? 0 : -1;
        h->why = 2;
    }
    return h;
}

/* The user at the other end of an accepted loopback connection, or -1. Only
 * Linux publishes this; the caller treats unknown as refused. */
int64_t dev_live_peer(struct live *h) {
#ifdef __linux__
    struct sockaddr_in here, there;
    socklen_t a = sizeof here, b = sizeof there;
    if (h->kind != SOCKET || getsockname(h->in, (struct sockaddr *)(void *)&here, &a) ||
        getpeername(h->in, (struct sockaddr *)(void *)&there, &b)) return -1;
    FILE *f = fopen("/proc/net/tcp", "re");
    if (!f) return -1;
    char line[512];
    long long found = -1;
    while (fgets(line, sizeof line, f)) {
        unsigned from, from_port, to, to_port, state;
        long long uid;
        /* Their row: local is their end, remote is ours. */
        if (sscanf(line, " %*d: %8X:%4X %8X:%4X %2X %*X:%*X %*X:%*X %*X %lld",
                   &from, &from_port, &to, &to_port, &state, &uid) != 6) continue;
        if (state == 1 && from == there.sin_addr.s_addr && to == here.sin_addr.s_addr &&
            from_port == ntohs(there.sin_port) && to_port == ntohs(here.sin_port)) { found = uid; break; }
    }
    fclose(f);
    return found;
#else
    (void)h;
    return -1;
#endif
}

/* ---- upstream ----------------------------------------------------------- */

#include "exit_guard.h"

static curl_socket_t open_checked(void *ctx, curlsocktype purpose, struct curl_sockaddr *to) {
    struct live *h = ctx;
    struct address a;
    if (purpose != CURLSOCKTYPE_IPCXN || !plain(&to->addr, &a) ||
        !(h->browser_exit ? exit_allowed(&a, h->deny, h->browser_exit == 2) : permitted(&a, h->self, h->deny))) {
        h->why = 1;
        return CURL_SOCKET_BAD;
    }
    int fd = socket(to->family, to->socktype, to->protocol);
    if (fd < 0) return CURL_SOCKET_BAD;
    if (fcntl(fd, F_SETFD, FD_CLOEXEC)) { close(fd); return CURL_SOCKET_BAD; }
    return fd;
}

/* A function of the TLS library that libcurl brought along. macOS programs hold
 * a second TLS library whose functions have the same names, and handing it the
 * first one's objects corrupts memory. So there the library is named. */
static void *tls_function(const char *name) {
#ifdef __APPLE__
    for (uint32_t i = 0; i < _dyld_image_count(); ++i) {
        const char *path = _dyld_get_image_name(i);
        if (!path || !strstr(path, "/libssl.")) continue;
        void *library = dlopen(path, RTLD_LAZY | RTLD_NOLOAD);
        if (!library) continue;
        void *found = dlsym(library, name);
        dlclose(library);
        return found;
    }
    return NULL;
#else
    return dlsym(RTLD_DEFAULT, name);
#endif
}

/* libcurl tells OpenSSL to take a connection that merely broke off for one that
 * was closed properly. Whoever cuts the line could then shorten an answer that
 * ends with its connection, and nobody would notice. Take that back. Apple's
 * library has no such option, and `goodbye` below decides alone. */
static CURLcode strict_end(CURL *easy, void *context, void *unused) {
    (void)easy;
    (void)unused;
#ifndef __APPLE__
    uint64_t (*clear)(void *, uint64_t);
    *(void **)&clear = tls_function("SSL_CTX_clear_options");
    if (clear) clear(context, UINT64_C(1) << 7); /* SSL_OP_IGNORE_UNEXPECTED_EOF */
#else
    (void)context;
#endif
    return CURLE_OK;
}

/* Whether the other side said that it was done, rather than just went away.
 * What cannot be known counts as cut. */
static int goodbye(struct live *h) {
    if (!h->tls) return 1;
    struct curl_tlssessioninfo *info = NULL;
    int (*seen)(const void *);
    *(void **)&seen = tls_function("SSL_get_shutdown");
    return seen && curl_easy_getinfo(h->easy, CURLINFO_TLS_SSL_PTR, &info) == CURLE_OK && info &&
           info->backend == CURLSSLBACKEND_OPENSSL && info->internals && (seen(info->internals) & 2);
}

/* Connect to `scheme://host:port` and stop there. TLS verifies the certificate
 * and the name. `ca` replaces the system roots for a fixture and can never
 * turn verification off. The Blood caller validated `origin`. */
void *dev_live_upstream(const char *origin, size_t on, const char *ca, size_t cn,
                        const char *deny, size_t dn, int32_t self) {
    char url[512], bundle[PATH_MAX];
    if (!terminated(origin, on, url, sizeof url) || (cn && !terminated(ca, cn, bundle, sizeof bundle)) ||
        dn > 65536 || (dn && memchr(deny, 0, dn))) return NULL;
    struct live *h = track(UPSTREAM);
    if (!h) return NULL;
    h->state = 0;
    h->self = self;
    h->tls = !strncmp(url, "https:", 6);
    if (dn) {
        h->deny = malloc(dn + 1);
        if (!h->deny) goto fail;
        memcpy(h->deny, deny, dn);
        h->deny[dn] = 0;
    }
    h->easy = curl_easy_init();
    h->multi = curl_multi_init();
    if (!h->easy || !h->multi) goto fail;
#define SET(opt, val) if (curl_easy_setopt(h->easy, CURLOPT_##opt, val) != CURLE_OK) goto fail
    SET(URL, url);
    SET(CONNECT_ONLY, 1L);
    SET(FRESH_CONNECT, 1L);
    SET(HTTP_VERSION, CURL_HTTP_VERSION_1_1);
    SET(SSL_ENABLE_ALPN, 0L);
    if (h->tls && !runner_tls(h->easy, cn ? bundle : NULL, 0)) goto fail;
    SET(PROXY, "");
    SET(NOPROXY, "*");
    SET(NOSIGNAL, 1L);
    SET(FOLLOWLOCATION, 0L);
    SET(CONNECTTIMEOUT_MS, 20000L);
    SET(OPENSOCKETFUNCTION, open_checked);
    SET(OPENSOCKETDATA, h);
    SET(TCP_NODELAY, 1L);
#undef SET
    /* Refused by TLS libraries that have no such context. */
    (void)curl_easy_setopt(h->easy, CURLOPT_SSL_CTX_FUNCTION, strict_end);
    if (curl_multi_add_handle(h->multi, h->easy) != CURLM_OK) goto fail;
    return h;
fail:
    if (h->easy) curl_easy_cleanup(h->easy);
    if (h->multi) curl_multi_cleanup(h->multi);
    untrack(h);
    return NULL;
}

/* The browser itself negotiates TLS inside this byte stream. libcurl
 * connects to a checked address, never sends HTTP or follows a redirect. */
void *dev_exit_site(const char *host, size_t n, uint64_t port, const char *deny, size_t dn, int32_t known) {
    char name[254], url[300];
    if ((port != 80 && port != 443) || !terminated(host, n, name, sizeof name)) return NULL;
    if (strchr(name, ':')) {
        struct in6_addr ip;
        if (inet_pton(AF_INET6, name, &ip) != 1) return NULL;
        snprintf(url, sizeof url, "http://[%s]:%u", name, (unsigned)port);
    } else {
        if (strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.-_") != n) return NULL;
        snprintf(url, sizeof url, "http://%s:%u", name, (unsigned)port);
    }
    struct live *h = dev_live_upstream(url, strlen(url), "", 0, deny, dn, 0);
    if (h) h->browser_exit = known ? 2 : 1;
    return h;
}

int32_t dev_live_ready(struct live *h) {
    if (h->state) return h->state;
    if (h->kind == SOCKET) {
        struct pollfd p = {.fd = h->in, .events = POLLOUT};
        if (poll(&p, 1, 0) <= 0) return 0;
        int error = 0;
        socklen_t n = sizeof error;
        if (getsockopt(h->in, SOL_SOCKET, SO_ERROR, &error, &n)) error = errno;
        return h->state = error ? -1 : 1;
    }
    if (h->kind != UPSTREAM) return -1;
    int active = 0, left = 0;
    if (curl_multi_perform(h->multi, &active) != CURLM_OK) { h->why = 2; return h->state = -1; }
    CURLMsg *done;
    while ((done = curl_multi_info_read(h->multi, &left))) {
        if (done->msg != CURLMSG_DONE) continue;
        CURLcode rc = done->data.result;
        if (rc == CURLE_OK) {
            curl_socket_t fd = CURL_SOCKET_BAD;
            if (curl_easy_getinfo(h->easy, CURLINFO_ACTIVESOCKET, &fd) == CURLE_OK && fd != CURL_SOCKET_BAD) {
                h->in = h->out = fd;
                return h->state = 1;
            }
        }
        if (h->why != 1 || rc == CURLE_PEER_FAILED_VERIFICATION)
            h->why = rc == CURLE_PEER_FAILED_VERIFICATION || rc == CURLE_SSL_CONNECT_ERROR ||
                     rc == CURLE_SSL_CACERT_BADFILE ? 3 : 2;
        return h->state = -1;
    }
    return 0;
}

int32_t dev_live_why(struct live *h) { return h->why; }

/* ---- processes ---------------------------------------------------------- */

static char **split(const char *text, size_t n, char **block) {
    size_t count = 0;
    if (!n || n > 1048576 || text[n - 1]) return NULL;
    for (size_t i = 0; i < n; ++i) count += !text[i];
    char **list = calloc(count + 1, sizeof *list);
    *block = malloc(n);
    if (!list || !*block) { free(list); free(*block); *block = NULL; return NULL; }
    memcpy(*block, text, n);
    char *at = *block;
    for (size_t i = 0; i < count; ++i) { list[i] = at; at += strlen(at) + 1; }
    return list;
}

/* High descriptors, so that no dup2 in the child can overwrite another. */
static int raised(int fd) {
    if (fd < 0) return -1;
    int high = fcntl(fd, F_DUPFD_CLOEXEC, 16);
    close(fd);
    return high;
}

static int channel(int ends[2]) {
    if (pipe(ends)) { ends[0] = ends[1] = -1; return 0; }
    ends[0] = raised(ends[0]);
    ends[1] = raised(ends[1]);
    return ends[0] >= 0 && ends[1] >= 0;
}

static void drop(int fd) { if (fd >= 0) close(fd); }

/* Start argv[0] in a process group of its own, with exactly the environment
 * given: fd 3 reads what we write, fd 4 is what we read, stderr is kept as a
 * short tail. NUL ends every argument and variable. */
void *dev_live_spawn(const char *args, size_t an, const char *vars, size_t vn) {
    char *arg_block = NULL, *var_block = NULL;
    char **argv = split(args, an, &arg_block), **envp = split(vars, vn, &var_block);
    int to[2] = {-1, -1}, from[2] = {-1, -1}, err[2] = {-1, -1}, told[2] = {-1, -1};
    struct live *h = NULL;
    int null = raised(open("/dev/null", O_RDWR | O_CLOEXEC));
    if (!argv || !envp || argv[0][0] != '/' || null < 0 ||
        !channel(to) || !channel(from) || !channel(err) || !channel(told)) goto done;
    h = track(CHILD);
    if (!h || !(h->tail = malloc(TAIL))) { if (h) { untrack(h); h = NULL; } goto done; }
#ifdef __linux__
    pid_t parent = getpid();
#endif
    pid_t pid = fork();
    if (pid == 0) {
        (void)dev_own_group(0);
#ifdef __linux__
        /* A runner that dies without cleaning up takes its browser along. */
        prctl(PR_SET_PDEATHSIG, SIGTERM);
        if (getppid() != parent) _exit(127);
#ifdef PR_CAP_AMBIENT
        prctl(PR_CAP_AMBIENT, PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0);
#endif
#endif
        signal(SIGPIPE, SIG_DFL);
        signal(SIGTERM, SIG_DFL);
        signal(SIGINT, SIG_DFL);
        sigset_t none;
        sigemptyset(&none);
        sigprocmask(SIG_SETMASK, &none, NULL);
        umask(077);
        if (dup2(null, 0) >= 0 && dup2(null, 1) >= 0 && dup2(err[1], 2) >= 0 &&
            dup2(to[0], 3) >= 0 && dup2(from[1], 4) >= 0) {
            for (int fd = 5; fd < 16; ++fd) close(fd);
            dev_files_back();
            execve(argv[0], argv, envp);
        }
        int code = errno;
        ssize_t ignored = write(told[1], &code, sizeof code);
        (void)ignored;
        _exit(127);
    }
    if (pid < 0) { untrack(h); h = NULL; goto done; }
    setpgid(pid, pid);
    h->pid = pid;
    close(told[1]);
    told[1] = -1;
    int code = 0;
    ssize_t n;
    do { n = read(told[0], &code, sizeof code); } while (n < 0 && errno == EINTR);
    if (n > 0 || !nonblocking(to[1]) || !nonblocking(from[0]) || !nonblocking(err[0])) {
        kill(-pid, SIGKILL);
        while (waitpid(pid, NULL, 0) < 0 && errno == EINTR) {}
        untrack(h);
        h = NULL;
        goto done;
    }
    h->out = to[1];
    h->in = from[0];
    h->err = err[0];
    to[1] = from[0] = err[0] = -1;
done:
    drop(null);
    for (int i = 0; i < 2; ++i) { drop(to[i]); drop(from[i]); drop(err[i]); drop(told[i]); }
    free(argv); free(envp); free(arg_block); free(var_block);
    return h;
}

uint64_t dev_live_pid(struct live *h) { return h->pid > 0 ? (uint64_t)h->pid : 0; }

/* Keep only the newest bytes. The pipe must drain or the browser would block. */
static void drain(struct live *h) {
    uint8_t part[1024];
    while (h->err >= 0) {
        ssize_t n = read(h->err, part, sizeof part);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 && errno == EAGAIN) return;
        if (n <= 0) { close(h->err); h->err = -1; return; }
        size_t add = (size_t)n;
        if (h->tail_len + add > TAIL) {
            size_t cut = h->tail_len + add - TAIL;
            memmove(h->tail, h->tail + cut, h->tail_len - cut);
            h->tail_len -= cut;
        }
        memcpy(h->tail + h->tail_len, part, add);
        h->tail_len += add;
    }
}

int64_t dev_live_tail(struct live *h, uint8_t *out, size_t cap) {
    if (h->kind != CHILD) return 0;
    drain(h);
    size_t n = h->tail_len < cap ? h->tail_len : cap;
    memcpy(out, h->tail + h->tail_len - n, n);
    return (int64_t)n;
}

/* The process is left unreaped, so its number still names its group. */
int32_t dev_live_exited(struct live *h) {
    if (h->kind != CHILD || h->reaped) return 1;
    drain(h);
    siginfo_t info;
    memset(&info, 0, sizeof info);
    if (waitid(P_PID, (id_t)h->pid, &info, WEXITED | WNOHANG | WNOWAIT)) return errno != EINTR;
    return info.si_pid == h->pid;
}

/* Whether a process with this number exists. Never sends a signal. Anything
 * but a definite "no such process" counts as alive. */
int32_t dev_live_alive(uint64_t pid) {
    if (pid < 1 || pid > INT32_MAX) return 1;
    return !(kill((pid_t)pid, 0) && errno == ESRCH);
}

uint64_t dev_live_self(void) { return (uint64_t)getpid(); }

/* ---- profile files ------------------------------------------------------ */

int64_t dev_live_hostname(uint8_t *out, size_t cap) {
    char name[256];
    if (gethostname(name, sizeof name)) return -1;
    name[sizeof name - 1] = 0;
    size_t n = strlen(name);
    if (n > cap) return -1;
    memcpy(out, name, n);
    return (int64_t)n;
}

/* The text of a symbolic link: 0 when nothing is there, -1 when it is no link. */
int64_t dev_live_readlink(const char *path, size_t n, uint8_t *out, size_t cap) {
    char name[PATH_MAX];
    if (!terminated(path, n, name, sizeof name)) return -1;
    ssize_t got = readlink(name, (char *)out, cap);
    if (got < 0) return errno == ENOENT ? 0 : -1;
    return (size_t)got == cap ? -1 : (int64_t)got;
}

/* Remove a link only while it still says what the caller judged. */
int32_t dev_live_unlink(const char *path, size_t n, const char *expect, size_t en) {
    char name[PATH_MAX], now[1024];
    if (!terminated(path, n, name, sizeof name)) return 0;
    ssize_t got = readlink(name, now, sizeof now);
    if (got < 0) return errno == ENOENT;
    if ((size_t)got != en || memcmp(now, expect, en)) return 0;
    return !unlink(name) || errno == ENOENT;
}

/* An advisory lock held until the handle closes, or NULL when another runner
 * holds it. The file itself stays. */
void *dev_live_hold(const char *path, size_t n) {
    char name[PATH_MAX];
    struct stat st;
    if (!terminated(path, n, name, sizeof name)) return NULL;
    int fd = open(name, O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) return NULL;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != getuid() || flock(fd, LOCK_EX | LOCK_NB)) {
        close(fd);
        return NULL;
    }
    struct live *h = track(HOLD);
    if (!h) { close(fd); return NULL; }
    h->in = fd;
    return h;
}

/* A directory of ours alone: owned by this user, no link, mode 0700. */
int32_t dev_live_private(const char *path, size_t n) {
    char name[PATH_MAX];
    struct stat st;
    if (!terminated(path, n, name, sizeof name)) return 0;
    if (mkdir(name, 0700) && errno != EEXIST) return 0;
    int fd = open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return 0;
    int ok = !fstat(fd, &st) && st.st_uid == getuid() && ((st.st_mode & 0777) == 0700 || !fchmod(fd, 0700));
    close(fd);
    return ok;
}

/* An executable regular file at an absolute path. */
int32_t dev_live_program(const char *path, size_t n) {
    char name[PATH_MAX];
    struct stat st;
    return terminated(path, n, name, sizeof name) && name[0] == '/' && !stat(name, &st) &&
           S_ISREG(st.st_mode) && !access(name, X_OK);
}

/* ---- streams ------------------------------------------------------------ */

void *dev_live_stdio(void) {
    struct live *h = track(STDIO);
    if (!h) return NULL;
    h->in = 0;
    h->out = 1;
    return h;
}

/* Our own stdin and stdout may be shared with other processes, so they stay
 * blocking and are only touched once poll says the call cannot block. */
static int at_once(int fd, short events) {
    struct pollfd p = {.fd = fd, .events = events};
    return poll(&p, 1, 0) > 0;
}

int64_t dev_live_read(struct live *h, uint8_t *out, size_t cap) {
    if (h->kind == LISTENER || h->kind == HOLD || h->state != 1 || !cap) return -2;
    if (h->kind == CHILD) drain(h);
    h->want_read = 0;
    if (h->kind == UPSTREAM) {
        size_t n = 0;
        CURLcode rc = curl_easy_recv(h->easy, out, cap, &n);
        if (rc == CURLE_AGAIN) { h->want_read = 1; return 0; }
        return rc != CURLE_OK ? -2 : n ? (int64_t)n : goodbye(h) ? -1 : -2;
    }
    if (h->in < 0) return -1;
    if (h->kind == STDIO && !at_once(h->in, POLLIN)) { h->want_read = 1; return 0; }
    ssize_t n;
    do { n = read(h->in, out, cap); } while (n < 0 && errno == EINTR);
    if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) { h->want_read = 1; return 0; }
    return n > 0 ? n : n ? -2 : -1;
}

int64_t dev_live_write(struct live *h, const uint8_t *data, size_t size) {
    if (h->kind == LISTENER || h->kind == HOLD || h->state != 1 || !size) return -2;
    h->want_write = 0;
    if (h->kind == UPSTREAM) {
        /* TLS has already sealed the record it could not send. It wants the same
         * bytes from the same place again, while the caller's queue may have
         * grown and moved. So a record waits in a buffer of its own. The queue
         * still begins with these bytes: they leave it once they are sent. */
        if (!h->record && !(h->record = malloc(RECORD))) return -2;
        if (!h->record_len) {
            h->record_len = size < RECORD ? size : RECORD;
            memcpy(h->record, data, h->record_len);
        }
        if (size < h->record_len) return -2;
        size_t n = 0;
        CURLcode rc = curl_easy_send(h->easy, h->record, h->record_len, &n);
        if (rc == CURLE_AGAIN || (rc == CURLE_OK && !n)) { h->want_write = 1; return 0; }
        h->record_len = 0;
        return rc == CURLE_OK ? (int64_t)n : -2;
    }
    if (h->out < 0) return -2;
    if (h->kind == STDIO) {
        if (!at_once(h->out, POLLOUT)) { h->want_write = 1; return 0; }
        if (size > PIPE_BUF) size = PIPE_BUF;
    }
    ssize_t n;
    do { n = write(h->out, data, size); } while (n < 0 && errno == EINTR);
    if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) { h->want_write = 1; return 0; }
    return n > 0 ? n : -2;
}

/* No more to send. The other side can still finish what it was sending. */
void dev_live_shut(struct live *h) {
    if (h->kind == SOCKET && h->out >= 0) shutdown(h->out, SHUT_WR);
}

/* Sleep until a side that would have blocked can move, or `ms` passes. */
void dev_live_wait(uint64_t ms) {
    size_t count = 0, used = 0;
    if (ms > 1000) ms = 1000;
    for (struct live *h = all; h; h = h->next) count += 3;
    struct pollfd *set = calloc(count + 1, sizeof *set);
    for (struct live *h = all; set && h; h = h->next) {
        if (h->state == 0) {
            if (h->kind == SOCKET) set[used++] = (struct pollfd){.fd = h->in, .events = POLLOUT};
            else if (ms > 10) ms = 10; /* libcurl owns these descriptors for now */
            continue;
        }
        if (h->state != 1) continue;
        if (h->want_read && h->in >= 0) set[used++] = (struct pollfd){.fd = h->in, .events = POLLIN};
        if (h->want_write && h->out >= 0) set[used++] = (struct pollfd){.fd = h->out, .events = POLLOUT};
        if (h->err >= 0) set[used++] = (struct pollfd){.fd = h->err, .events = POLLIN};
    }
    poll(set, (nfds_t)used, (int)ms);
    for (struct live *h = all; set && h; h = h->next) if (h->err >= 0) drain(h);
    free(set);
}

static void release(struct live *h, int hard) {
    if (h->kind == CHILD) {
        /* The group goes while its leader is still unreaped: until then no
         * other process can have been given that number. */
        kill(-h->pid, SIGKILL);
        kill(h->pid, SIGKILL);
        while (waitpid(h->pid, NULL, 0) < 0 && errno == EINTR) {}
        h->reaped = 1;
        drop(h->err);
    }
    if (hard && (h->kind == SOCKET || h->kind == UPSTREAM) && h->in >= 0) {
        struct linger now = {.l_onoff = 1, .l_linger = 0};
        setsockopt(h->in, SOL_SOCKET, SO_LINGER, &now, sizeof now);
    }
    if (h->kind == UPSTREAM) {
        curl_multi_remove_handle(h->multi, h->easy);
        curl_easy_cleanup(h->easy);
        curl_multi_cleanup(h->multi);
    } else if (h->kind != STDIO) {
        drop(h->in);
        if (h->out != h->in) drop(h->out);
    }
    untrack(h);
}

void dev_live_close(struct live *h) { release(h, 0); }

/* A cut connection, so that a shortened answer cannot pass for a whole one. */
void dev_live_abort(struct live *h) { release(h, 1); }
