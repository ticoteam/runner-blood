// Preloaded into one glibc program to tell what it holds from what the allocator keeps.
// It counts every live block exactly, samples the call stack of one block in EVERY, and writes a line
// every ten seconds. When HEAP_LOG.dump appears it writes the sampled blocks still alive, trims the
// allocator, and removes that file.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <execinfo.h>
#include <fcntl.h>
#include <malloc.h>
#include <pthread.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

extern void *__libc_malloc(size_t), *__libc_calloc(size_t, size_t), *__libc_realloc(void *, size_t), *__libc_memalign(size_t, size_t);
extern void __libc_free(void *);

enum { EVERY = 16, SLOTS = 1 << 20, PROBES = 16, DEPTH = 28, BUCKETS = 1024 };
typedef struct { _Atomic uintptr_t block; uint32_t size, born; int depth; void *stack[DEPTH]; } Slot;
static Slot *slots;
static _Atomic long live_bytes, live_blocks, dropped, buckets[BUCKETS + 1];
static _Atomic int watching;
static __thread int inside;
static __thread unsigned turn;
static char path[512], trigger[520];
static time_t began;

static time_t now(void) { struct timespec t; clock_gettime(CLOCK_MONOTONIC, &t); return t.tv_sec; }
static size_t place(uintptr_t block) { return (block >> 4) * 0x9E3779B97F4A7C15ull >> 44; }

static void count(void *block, long sign) {
    long size = malloc_usable_size(block);
    atomic_fetch_add_explicit(&live_bytes, sign * size, memory_order_relaxed);
    atomic_fetch_add_explicit(&live_blocks, sign, memory_order_relaxed);
    long bucket = size / 16;
    atomic_fetch_add_explicit(&buckets[bucket < BUCKETS ? bucket : BUCKETS], sign, memory_order_relaxed);
}

static void *born(void *block) {
    if (!block) return block;
    count(block, 1);
    if (!atomic_load_explicit(&watching, memory_order_relaxed) || inside || ++turn % EVERY) return block;
    inside = 1;
    size_t first = place((uintptr_t)block);
    int step = 0;
    for (; step < PROBES; step++) {
        Slot *slot = &slots[(first + step) % SLOTS];
        uintptr_t empty = 0;
        if (atomic_compare_exchange_strong(&slot->block, &empty, 1)) {
            slot->size = malloc_usable_size(block);
            slot->born = now() - began;
            slot->depth = backtrace(slot->stack, DEPTH);
            atomic_store(&slot->block, (uintptr_t)block);
            break;
        }
    }
    if (step == PROBES) atomic_fetch_add(&dropped, 1);
    inside = 0;
    return block;
}

static void gone(void *block) {
    count(block, -1);
    if (!atomic_load_explicit(&watching, memory_order_relaxed)) return;
    size_t first = place((uintptr_t)block);
    for (int step = 0; step < PROBES; step++) {
        Slot *slot = &slots[(first + step) % SLOTS];
        if (atomic_load_explicit(&slot->block, memory_order_relaxed) == (uintptr_t)block) {
            atomic_store(&slot->block, 0);
            return;
        }
    }
}

void *malloc(size_t size) { return born(__libc_malloc(size)); }
void *calloc(size_t many, size_t size) { return born(__libc_calloc(many, size)); }
void free(void *block) { if (block) { int kept = errno; gone(block); __libc_free(block); errno = kept; } }
void *realloc(void *block, size_t size) {
    if (!block) return malloc(size);
    if (!size) { free(block); return NULL; }
    gone(block);
    void *moved = __libc_realloc(block, size);
    if (!moved) { count(block, 1); return NULL; }
    return born(moved);
}
void *memalign(size_t align, size_t size) { return born(__libc_memalign(align, size)); }
void *aligned_alloc(size_t align, size_t size) { return memalign(align, size); }
int posix_memalign(void **out, size_t align, size_t size) {
    void *block = memalign(align, size);
    if (!block) return ENOMEM;
    *out = block;
    return 0;
}

static void say(int file, const char *text, int size) { if (write(file, text, size) != size) _exit(97); }

static void line(int file, const char *what) {
    struct mallinfo2 info = mallinfo2();
    long rss = 0, anon = 0;
    char text[4096];
    int status = open("/proc/self/status", O_RDONLY | O_CLOEXEC);
    ssize_t size = status < 0 ? 0 : read(status, text, sizeof text - 1);
    if (status >= 0) close(status);
    text[size > 0 ? size : 0] = 0;
    char *found = strstr(text, "VmRSS:");
    if (found) rss = atol(found + 6);
    if ((found = strstr(text, "RssAnon:"))) anon = atol(found + 8);
    char row[512];
    say(file, row, snprintf(row, sizeof row, "%s %ld live_kb %ld blocks %ld heaps_kb %zu mapped_kb %zu free_kb %zu rss_kb %ld anon_kb %ld dropped %ld\n",
        what, (long)(now() - began), live_bytes / 1024, live_blocks, info.arena / 1024, info.hblkhd / 1024, info.fordblks / 1024, rss, anon, dropped));
}

static void sizes(int file) {
    char row[128];
    for (int bucket = 0; bucket <= BUCKETS; bucket++)
        if (buckets[bucket]) say(file, row, snprintf(row, sizeof row, "size %ld %d %ld\n", (long)(now() - began), bucket * 16, buckets[bucket]));
}

static void *look(void *unused) {
    (void)unused;
    inside = 1;
    int file = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
    char row[128 + DEPTH * 20], maps[65536];
    if (file < 0) _exit(96);
    for (long second = 0;; second++, sleep(1)) {
        if (second % 10 == 0) line(file, "look");
        if (second % 600 == 599) sizes(file);
        if (access(trigger, F_OK)) continue;
        line(file, "idle");
        sizes(file);
        int from = open("/proc/self/maps", O_RDONLY | O_CLOEXEC);
        for (ssize_t size; (size = read(from, maps, sizeof maps)) > 0;) say(file, maps, size);
        close(from);
        for (size_t at = 0; at < SLOTS; at++) {
            Slot *slot = &slots[at];
            if (atomic_load(&slot->block) < 2) continue;
            int size = snprintf(row, sizeof row, "held %u %u", slot->born, slot->size);
            for (int step = 0; step < slot->depth; step++) size += snprintf(row + size, sizeof row - size, " %p", slot->stack[step]);
            row[size++] = '\n';
            say(file, row, size);
        }
        malloc_trim(0);
        line(file, "trimmed");
        unlink(trigger);
    }
    return NULL;
}

__attribute__((constructor)) static void start(void) {
    const char *log = getenv("HEAP_LOG"), *program = getenv("HEAP_PROGRAM");
    char self[512];
    ssize_t size = readlink("/proc/self/exe", self, sizeof self - 1);
    if (!log || !program || size < 0) return;
    self[size] = 0;
    if (strcmp(self, program)) return;
    snprintf(path, sizeof path, "%s", log);
    snprintf(trigger, sizeof trigger, "%s.dump", log);
    unsetenv("LD_PRELOAD");  // Not for the programs this one starts.
    began = now();
    slots = __libc_calloc(SLOTS, sizeof *slots);
    void *warm[4];
    if (!slots) return;
    inside = 1;
    backtrace(warm, 4);  // Loads the unwinder, which allocates.
    pthread_t thread;
    pthread_create(&thread, NULL, look, NULL);
    inside = 0;
    atomic_store(&watching, 1);
}
