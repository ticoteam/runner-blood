/* A private, bounded journal for the running registration. The scheduler
 * supplies only formatted, approved fields. Its thread never touches a log
 * file, even if the disk has stopped answering. */
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#include <mach/mach.h>
#else
#define _POSIX_C_SOURCE 200809L
#endif
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

enum { QUEUE_SIZE = 4096, LINE_SIZE = 8192, FILE_SIZE = 10 * 1024 * 1024 };
static const char *const files[] = {
    "flight.ndjson", "flight.ndjson.1", "flight.ndjson.2", "flight.ndjson.3", "flight.ndjson.4"
};

static int state_dir = -1;
static pthread_mutex_t guard = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static struct {
    char *line[QUEUE_SIZE];
    unsigned head, count;
    uint64_t turns, dropped;
    int stopping, finished;
} queue;

static int private_file(const struct stat *s) {
    return S_ISREG(s->st_mode) && s->st_nlink == 1 && s->st_uid == geteuid() && !(s->st_mode & 077);
}

/* Relative to the descriptor retained at startup, never the scheduler's
 * current directory (which can belong to a different user on each turn). */
static int rotate(void) {
    for (int i = 0; i < 5; ++i) {
        struct stat st;
        if (fstatat(state_dir, files[i], &st, AT_SYMLINK_NOFOLLOW)) {
            if (errno != ENOENT) return 0;
        } else if (!private_file(&st)) return 0;
    }
    if (unlinkat(state_dir, files[4], 0) && errno != ENOENT) return 0;
    for (int i = 4; i; --i)
        if (renameat(state_dir, files[i-1], state_dir, files[i]) && errno != ENOENT) return 0;
    return 1;
}

static int append_line(const char *line) {
    const size_t len = strlen(line);
    for (int pass = 0; pass < 2; ++pass) {
        struct stat st;
        int fd = openat(state_dir, files[0], O_APPEND | O_WRONLY | O_CREAT |
                        O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, 0600);
        if (fd < 0) return 0;
        if (fstat(fd, &st) || !private_file(&st)) { close(fd); return 0; }
        if (st.st_size > (off_t)(FILE_SIZE - len)) {
            close(fd);
            if (pass || !rotate()) return 0;
            continue;
        }
        size_t pos = 0;
        while (pos < len) {
            ssize_t n = write(fd, line + pos, len - pos);
            if (n > 0) pos += (size_t)n;
            else if (n == 0 || errno != EINTR) break;
        }
        return close(fd) == 0 && pos == len;
    }
    return 0;
}

static long long millis(struct timeval value) {
    return (long long)value.tv_sec * 1000 + value.tv_usec / 1000;
}

static long long resident_bytes(void) {
#ifdef __APPLE__
    mach_task_basic_info_data_t info;
    mach_msg_type_number_t n = MACH_TASK_BASIC_INFO_COUNT;
    if (task_info(mach_task_self(), MACH_TASK_BASIC_INFO, (task_info_t)&info, &n) == KERN_SUCCESS)
        return (long long)info.resident_size;
#else
    FILE *f = fopen("/proc/self/statm", "re");
    if (f) {
        long long pages = 0;
        int ok = fscanf(f, "%*s %lld", &pages);
        fclose(f);
        if (ok == 1) return pages * sysconf(_SC_PAGESIZE);
    }
#endif
    return 0;
}

static int sample(uint64_t turns, uint64_t dropped) {
    char line[512];
    struct timespec now;
    struct rusage own = {0}, children = {0};
    clock_gettime(CLOCK_REALTIME, &now);
    getrusage(RUSAGE_SELF, &own);
    getrusage(RUSAGE_CHILDREN, &children);
    int n = snprintf(line, sizeof line,
        "{\"v\":1,\"kind\":\"runner.process\",\"ts\":%lld.%03ld,"
        "\"cpu_user_ms\":%lld,\"cpu_system_ms\":%lld,\"children_cpu_ms\":%lld,"
        "\"rss_bytes\":%lld,\"turns\":%llu,\"dropped\":%llu}\n",
        (long long)now.tv_sec, now.tv_nsec / 1000000L,
        millis(own.ru_utime), millis(own.ru_stime), millis(children.ru_utime) + millis(children.ru_stime),
        resident_bytes(), (unsigned long long)turns, (unsigned long long)dropped);
    return n > 0 && (size_t)n < sizeof line && append_line(line);
}

static void *write_flight(void *unused) {
    (void)unused;
    struct timespec next, now;
    clock_gettime(CLOCK_MONOTONIC, &next);
    next.tv_sec += 60;
    pthread_mutex_lock(&guard);
    while (queue.count || !queue.stopping) {
        clock_gettime(CLOCK_MONOTONIC, &now);
        if (now.tv_sec > next.tv_sec || (now.tv_sec == next.tv_sec && now.tv_nsec >= next.tv_nsec)) {
            uint64_t turns = queue.turns, dropped = queue.dropped;
            queue.dropped = 0;
            next = now;
            next.tv_sec += 60;
            pthread_mutex_unlock(&guard);
            int ok = sample(turns, dropped);
            pthread_mutex_lock(&guard);
            if (!ok) queue.dropped += dropped + 1;
        } else if (queue.count) {
            char *line = queue.line[queue.head];
            queue.head = (queue.head + 1) % QUEUE_SIZE;
            --queue.count;
            pthread_mutex_unlock(&guard);
            int ok = append_line(line);
            free(line);
            pthread_mutex_lock(&guard);
            if (!ok) ++queue.dropped;
        } else {
            struct timespec until;
            clock_gettime(CLOCK_REALTIME, &until);
            until.tv_sec += next.tv_sec - now.tv_sec;
            until.tv_nsec += next.tv_nsec - now.tv_nsec;
            if (until.tv_nsec < 0) { --until.tv_sec; until.tv_nsec += 1000000000L; }
            if (until.tv_nsec >= 1000000000L) { ++until.tv_sec; until.tv_nsec -= 1000000000L; }
            pthread_cond_timedwait(&changed, &guard, &until);
        }
    }
    int dir = state_dir;
    state_dir = -1;
    pthread_mutex_unlock(&guard);
    close(dir);
    pthread_mutex_lock(&guard);
    queue.finished = 1;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&guard);
    return NULL;
}

/* Called once by 'run', while holding the registration lock. */
uint64_t dev_flight_begin(void) {
    if (state_dir != -1 || queue.stopping) return 0;
    state_dir = open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (state_dir < 0) return 0;
    pthread_t thread;
    if (pthread_create(&thread, NULL, write_flight, NULL)) {
        close(state_dir);
        state_dir = -1;
        return 0;
    }
    pthread_detach(thread);
    return (uint64_t)getpid();
}

void dev_flight_count(uint64_t turns) {
    pthread_mutex_lock(&guard);
    queue.turns = turns;
    pthread_mutex_unlock(&guard);
}

/* Helpers can run as a bot. They never open or inherit the journal.
 * A single, bounded list of events goes back with the normal helper reply. */
static char collected[16384];
static size_t used;
static int collecting;

void dev_flight_collect(void) { collecting = 1; }

uint64_t dev_flight_collected(char *out, size_t room) {
    size_t count = used;
    used = 0;
    if (count > room) return 0;
    memcpy(out, collected, count);
    return count;
}

uint64_t dev_flight_wall_ms(void) {
    struct timespec now;
    clock_gettime(CLOCK_REALTIME, &now);
    return (uint64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000L;
}

int32_t dev_flight_enabled(void) {
    pthread_mutex_lock(&guard);
    int32_t enabled = state_dir >= 0 && !queue.stopping;
    pthread_mutex_unlock(&guard);
    return enabled;
}

void dev_flight_send(const char *row, size_t size) {
    if (collecting) {
        if (size && size < LINE_SIZE && used + size + 1 <= sizeof collected) {
            if (used) collected[used++] = ',';
            memcpy(collected + used, row, size);
            used += size;
        }
        return;
    }
    pthread_mutex_lock(&guard);
    if (state_dir >= 0 && !queue.stopping) {
        char *line = NULL;
        if (queue.count < QUEUE_SIZE && size && size < LINE_SIZE) line = malloc(size + 2);
        if (!line) ++queue.dropped;
        else {
            memcpy(line, row, size);
            line[size] = '\n';
            line[size + 1] = 0;
            queue.line[(queue.head + queue.count++) % QUEUE_SIZE] = line;
            pthread_cond_signal(&changed);
        }
    }
    pthread_mutex_unlock(&guard);
}

/* Flush pending records on orderly shutdown, with a hard limit if a device hangs. */
void dev_flight_end(void) {
    struct timespec until;
    clock_gettime(CLOCK_REALTIME, &until);
    until.tv_nsec += 250000000L;
    if (until.tv_nsec >= 1000000000L) { ++until.tv_sec; until.tv_nsec -= 1000000000L; }
    pthread_mutex_lock(&guard);
    queue.stopping = 1;
    pthread_cond_signal(&changed);
    while (state_dir >= 0 && !queue.finished)
        if (pthread_cond_timedwait(&changed, &guard, &until)) break;
    pthread_mutex_unlock(&guard);
}
