// Preloaded into one glibc program (HELD_PROGRAM) to count the memory it holds: every block it has
// asked for and not given back. An allocator keeps freed memory for later, and how much of it varies
// from run to run, so the size of the process alone does not tell a leak from that.
// HELD_FILE gets four numbers, four times a second: the bytes and blocks held, the bytes the allocator
// has from the system, and the bytes left unfreed on purpose. With HELD_LEAK=n one freed block in n
// stays alive, which shows that the soak sees a leak.
// It also makes the names of the program's threads tell what they are. A thread starts with the name of the one
// that made it, so one that a worker of a pool leaves behind would pass for a worker: here it is "unnamed" until it
// is given a name. With HELD_THREADS=name a thread of that name is left behind every five seconds.
#define _GNU_SOURCE
#include <dlfcn.h>
#include <errno.h>
#include <fcntl.h>
#include <malloc.h>
#include <pthread.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <unistd.h>

extern void *__libc_malloc(size_t), *__libc_calloc(size_t, size_t), *__libc_realloc(void *, size_t), *__libc_memalign(size_t, size_t);
extern void __libc_free(void *);

static _Atomic long bytes, blocks, leaked, freed;
static _Atomic long leak;

static void *count(void *block, long sign) {
    if (!block) return block;
    atomic_fetch_add_explicit(&bytes, sign * (long)malloc_usable_size(block), memory_order_relaxed);
    atomic_fetch_add_explicit(&blocks, sign, memory_order_relaxed);
    return block;
}

void *malloc(size_t size) { return count(__libc_malloc(size), 1); }
void *calloc(size_t many, size_t size) { return count(__libc_calloc(many, size), 1); }
void *memalign(size_t align, size_t size) { return count(__libc_memalign(align, size), 1); }
void *aligned_alloc(size_t align, size_t size) { return memalign(align, size); }

void free(void *block) {
    if (!block) return;
    int before = errno;
    long every = atomic_load_explicit(&leak, memory_order_relaxed);
    if (every && atomic_fetch_add_explicit(&freed, 1, memory_order_relaxed) % every == 0) {
        atomic_fetch_add_explicit(&leaked, (long)malloc_usable_size(block), memory_order_relaxed);
        return;
    }
    count(block, -1);
    __libc_free(block);
    errno = before;
}

void *realloc(void *block, size_t size) {
    if (!block) return malloc(size);
    if (!size) { free(block); return NULL; }
    count(block, -1);
    void *moved = __libc_realloc(block, size);
    count(moved ? moved : block, 1);
    return moved;
}

int posix_memalign(void **out, size_t align, size_t size) {
    void *block = memalign(align, size);
    if (!block) return ENOMEM;
    *out = block;
    return 0;
}

struct Begin {
    void *(*run)(void *);
    void *with;
};

static void *begin(void *given) {
    struct Begin thread = *(struct Begin *)given;
    __libc_free(given);
    prctl(PR_SET_NAME, "unnamed");
    return thread.run(thread.with);
}

int pthread_create(pthread_t *thread, const pthread_attr_t *how, void *(*run)(void *), void *with) {
    static _Atomic(void *) next;
    int (*create)(pthread_t *, const pthread_attr_t *, void *(*)(void *), void *);
    void *found = next;
    if (!found) next = found = dlsym(RTLD_NEXT, "pthread_create");
    memcpy(&create, &found, sizeof create);
    struct Begin *given = __libc_malloc(sizeof *given);
    if (!given) return EAGAIN;
    *given = (struct Begin){run, with};
    int failed = create(thread, how, begin, given);
    if (failed) __libc_free(given);
    return failed;
}

static void *stay(void *name) {
    if (name) prctl(PR_SET_NAME, name);
    for (;;) pause();
    return NULL;
}

static void *tell(void *file) {
    const char *left = getenv("HELD_THREADS");
    pthread_t thread;
    prctl(PR_SET_NAME, "held-memory");
    for (long turn = 1;; turn++, usleep(250000)) {
        if (left && turn % 20 == 0 && pthread_create(&thread, NULL, stay, strcmp(left, "unnamed") ? (void *)left : NULL)) _exit(94);
        struct mallinfo2 heap = mallinfo2();
        long row[4] = {bytes, blocks, (long)(heap.arena + heap.hblkhd), leaked};
        if (pwrite((int)(long)file, row, sizeof row, 0) != sizeof row) _exit(97);
    }
    return NULL;
}

__attribute__((constructor)) static void start(void) {
    const char *program = getenv("HELD_PROGRAM"), *path = getenv("HELD_FILE"), *every = getenv("HELD_LEAK");
    char self[4096];
    ssize_t size = readlink("/proc/self/exe", self, sizeof self - 1);
    if (!program || !path || size < 0) return;
    self[size] = 0;
    if (strcmp(self, program)) return;
    int file = open(path, O_WRONLY | O_CREAT | O_CLOEXEC, 0600);
    if (file < 0) _exit(96);
    if (every) leak = atol(every);
    unsetenv("LD_PRELOAD");  // Not for the programs this one starts.
    sigset_t all, before;
    pthread_t thread;
    sigfillset(&all);  // The program's own threads take its signals.
    pthread_sigmask(SIG_SETMASK, &all, &before);
    if (pthread_create(&thread, NULL, tell, (void *)(long)file)) _exit(95);
    pthread_sigmask(SIG_SETMASK, &before, NULL);
}
