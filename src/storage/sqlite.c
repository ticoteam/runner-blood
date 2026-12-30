/* SQLite's transient binding and variable-length columns need an ABI that
 * works with Blood's borrowed slices. No SQL or runner policy crosses here. */
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _POSIX_C_SOURCE 200809L
#endif
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <time.h>
#include <unistd.h>
#include <sqlite3.h>

/* The test provider commits and closes before writing a prompt response.
 * Only a standalone synthetic rollback-mode snapshot can be read this way.
 * Never initiate recovery, create WAL sidecars, or trust arbitrary URI bytes. */
static int fixture_snapshot(const char *name, size_t n) {
    static const char prefix[] = "synthetic-acp-";
    size_t start = sizeof(prefix) - 1;
    if (n != start + 36 + 3 || memcmp(name, prefix, start) || strcmp(name + start + 36, ".db")) return 0;
    for (size_t i = 0; i < 36; i++) {
        char ch = name[start+i];
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (ch != '-') return 0;
        } else if (!((ch >= 'a' && ch <= 'f') || (ch >= '0' && ch <= '9'))) return 0;
    }
    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) return 0;
    struct stat st;
    unsigned char header[100];
    int ok = !fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_uid == getuid() && st.st_nlink == 1
             && st.st_size >= 512 && st.st_size <= 1048576
             && read(fd, header, sizeof(header)) == (ssize_t)sizeof(header)
             && !memcmp(header, "SQLite format 3", 16) && header[18] == 1 && header[19] == 1
             && !memcmp(header+24, header+92, 4) && !memcmp(header+68, "FACP", 4);
    close(fd);
    if (!ok) return 0;
    const char *suffix[] = {"-journal", "-wal", "-shm"};
    for (size_t i = 0; i < 3; i++) {
        char path[80];
        memcpy(path, name, n);
        memcpy(path+n, suffix[i], strlen(suffix[i]) + 1);
        if (!lstat(path, &st) || errno != ENOENT) return 0;
    }
    return 1;
}

/* SQLite opens its journal and shared memory again in the middle of a
 * statement, so each call on a store has the rights the store was opened with,
 * whichever bot the runner works for meanwhile (src/isolation/users.c). */
int32_t dev_act_now(void);
void dev_act_back(int32_t before);
static int32_t as_opener(int32_t who) {
    int32_t before = dev_act_now();
    if (who != before) dev_act_back(who);
    return before;
}

/* Room that is kept for the turns that already run. New work begins only while
 * it is there. When the disk is full it is given up, so that what those turns
 * say and how they end can still be saved. */
#define RESERVE "reserve"
enum { RESERVED = 16 << 20 };

static int64_t steady_ms(void) {
    struct timespec now;
    clock_gettime(CLOCK_MONOTONIC, &now);
    return (int64_t)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static int reserved(void) {
    struct stat st;
    return !lstat(RESERVE, &st) && S_ISREG(st.st_mode) && st.st_size == RESERVED;
}

static int reserve(void) {
    if (unlink(RESERVE) && errno != ENOENT) return 0;
    int fd = open(RESERVE, O_CREAT | O_EXCL | O_WRONLY | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd < 0) return 0;
#ifdef __APPLE__
    fstore_t want = {.fst_flags = F_ALLOCATEALL, .fst_posmode = F_PEOFPOSMODE, .fst_length = RESERVED};
    int ok = fcntl(fd, F_PREALLOCATE, &want) != -1 && !ftruncate(fd, RESERVED);
#else
    int ok = !posix_fallocate(fd, 0, RESERVED);
#endif
    close(fd);
    if (!ok) (void)unlink(RESERVE);
    return ok;
}

/* 1 while new work can be saved, looked at twice a second. A filesystem that
 * cannot tell or cannot set room aside is judged by its free space alone. */
int32_t blood_store_room(void) {
    static int64_t next;
    static int32_t room = 1;
    int64_t now = steady_ms();
    if (now < next) return room;
    next = now + 500;
    struct statvfs space;
    if (statvfs(".", &space)) return room = 1;
    uint64_t left = (uint64_t)space.f_bavail * space.f_frsize;
    int held = reserved();
    if (!held && left >= 2 * (uint64_t)RESERVED) return room = reserve() || left >= 3 * (uint64_t)RESERVED;
    return room = held && left >= RESERVED / 4;
}

/* The same question about another runner's state folder, which this only looks
 * at. A version that is tried there cannot work, or say so, without room. */
int32_t blood_store_room_in(const char *folder, size_t n) {
    char path[PATH_MAX];
    if (!n || n + sizeof "/" RESERVE > sizeof path) return 1;
    memcpy(path, folder, n);
    path[n] = 0;
    struct statvfs space;
    if (statvfs(path, &space)) return 1;
    memcpy(path + n, "/" RESERVE, sizeof "/" RESERVE);
    struct stat st;
    int held = !lstat(path, &st) && S_ISREG(st.st_mode) && st.st_size == RESERVED;
    return (uint64_t)space.f_bavail * space.f_frsize >= (held ? RESERVED / 4 : 2 * (uint64_t)RESERVED);
}

/* Under every write of the store. A full disk first costs the reserve. Then
 * the write waits a little, since leases are renewed meanwhile, and after one
 * such wait in vain the next writes fail at once until one succeeds. */
typedef ssize_t (*put_fn)(int, const void *, size_t, off_t);
typedef ssize_t (*append_fn)(int, const void *, size_t);
static put_fn put_at[2];
static append_fn put_next;
static int in_vain, starved;

static int again(ssize_t wrote, int64_t *until) {
    if (wrote >= 0) { in_vain = 0; return 0; }
    if (errno != ENOSPC && errno != EDQUOT) return 0;
    int why = errno;
    if (!unlink(RESERVE)) return 1;
    int64_t now = steady_ms();
    if (!*until) *until = now + 10000;
    if (in_vain || now >= *until) {
        in_vain = starved = 1;
        errno = why;
        return 0;
    }
    struct timespec pause = {.tv_nsec = 50000000};
    nanosleep(&pause, NULL);
    return 1;
}

static ssize_t guarded(put_fn put, int fd, const void *from, size_t n, off_t at) {
    int64_t until = 0;
    ssize_t wrote;
    do wrote = put(fd, from, n, at); while (again(wrote, &until));
    return wrote;
}
static ssize_t guarded_pwrite(int fd, const void *from, size_t n, off_t at) { return guarded(put_at[0], fd, from, n, at); }
static ssize_t guarded_pwrite64(int fd, const void *from, size_t n, off_t at) { return guarded(put_at[1], fd, from, n, at); }
static ssize_t guarded_write(int fd, const void *from, size_t n) {
    int64_t until = 0;
    ssize_t wrote;
    do wrote = put_next(fd, from, n); while (again(wrote, &until));
    return wrote;
}

/* 1 once a write has failed for want of room. */
int32_t blood_store_starved(void) { return starved; }

/* Only for a real runner, whose folder is its own. Before the first open. */
int32_t blood_store_guard(void) {
    sqlite3_vfs *vfs = sqlite3_vfs_find(NULL);
    if (put_next || !vfs || vfs->iVersion < 3 || !vfs->xSetSystemCall || !vfs->xGetSystemCall) return 0;
    put_next = (append_fn)vfs->xGetSystemCall(vfs, "write");
    put_at[0] = (put_fn)vfs->xGetSystemCall(vfs, "pwrite");
    put_at[1] = (put_fn)vfs->xGetSystemCall(vfs, "pwrite64");
    int set = 0;
    if (put_next) set += !vfs->xSetSystemCall(vfs, "write", (sqlite3_syscall_ptr)guarded_write);
    if (put_at[0]) set += !vfs->xSetSystemCall(vfs, "pwrite", (sqlite3_syscall_ptr)guarded_pwrite);
    if (put_at[1]) set += !vfs->xSetSystemCall(vfs, "pwrite64", (sqlite3_syscall_ptr)guarded_pwrite64);
    return set > 0;
}

/* One compiled statement. A kept one owns its text and returns to its slot.
 * Any other is freed when its single use ends. */
struct statement {
    sqlite3_stmt *stmt;
    char *text;
    size_t n;
    uint64_t used;
    int busy;
    int32_t who;
};

enum { KEPT = 32 };
struct store {
    sqlite3 *db;
    uint64_t clock, compiled;
    int32_t who;
    struct statement kept[KEPT];
};

void *blood_store_open(const uint8_t *path, size_t n, int32_t readonly) {
    if (!n || n > INT_MAX || memchr(path, 0, n)) return NULL;
    char *name = malloc(n + 1);
    if (!name) return NULL;
    memcpy(name, path, n);
    name[n] = 0;
    sqlite3 *db = NULL;
    struct store *s = NULL;
    if (!readonly) {
        int fd = open(name, O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
        if (fd < 0) goto done;
        struct stat st;
        int ok = fstat(fd, &st) == 0 && S_ISREG(st.st_mode)
                 && st.st_uid == getuid() && st.st_nlink == 1 && fchmod(fd, 0600) == 0;
        close(fd);
        if (!ok) goto done;
    }
    int flags = (readonly ? SQLITE_OPEN_READONLY : SQLITE_OPEN_READWRITE)
                | SQLITE_OPEN_FULLMUTEX | SQLITE_OPEN_NOFOLLOW;
    const char *target = name;
    char uri[96];
    if (readonly == 2) {
        if (!fixture_snapshot(name, n)) goto done;
        const char options[] = "?mode=ro&immutable=1";
        memcpy(uri, "file:", 5);
        memcpy(uri+5, name, n);
        memcpy(uri+5+n, options, sizeof(options));
        target = uri;
        flags |= SQLITE_OPEN_URI;
    }
    if (sqlite3_open_v2(target, &db, flags, NULL) != SQLITE_OK) {
        sqlite3_close(db);
        db = NULL;
    }
#ifdef __APPLE__
    /* The system read-only updater can require WAL sidecars even after
     * a full checkpoint. Ask SQLite to preserve them on clean close. */
    if (db && !readonly) {
        int persist = 1;
        if (sqlite3_file_control(db, "main", SQLITE_FCNTL_PERSIST_WAL, &persist) != SQLITE_OK) {
            sqlite3_close(db);
            db = NULL;
        }
    }
#endif
    if (db && !(s = calloc(1, sizeof *s))) sqlite3_close(db);
    if (s) { s->db = db; s->who = dev_act_now(); }
done:
    free(name);
    return s;
}

/* A statement left open would keep the connection and its locks alive. */
void blood_store_close(void *handle) {
    struct store *s = handle;
    int32_t before = as_opener(s->who);
    for (size_t i = 0; i < KEPT; i++) {
        sqlite3_finalize(s->kept[i].stmt);
        free(s->kept[i].text);
    }
    sqlite3_close_v2(s->db);
    free(s);
    dev_act_back(before);
}

void blood_store_timeout(void *handle, int32_t ms) {
    sqlite3_busy_timeout(((struct store *)handle)->db, ms);
}

/* Statements compiled on this connection, counted for the native tests. */
uint64_t blood_store_compiled(void *handle) { return ((struct store *)handle)->compiled; }

/* SQLite may apply a PRAGMA while compiling it, so stepping a kept one again
 * would silently change nothing. Keep only these verbs and compile the rest
 * every time. */
static int repeats(const char *text, size_t n) {
    static const char *const verbs[] = {
        "SELECT ", "INSERT ", "UPDATE ", "DELETE ", "BEGIN ", "COMMIT", "ROLLBACK"
    };
    while (n && (*text == ' ' || *text == '\n')) { text++; n--; }
    for (size_t i = 0; i < sizeof verbs / sizeof *verbs; i++) {
        size_t len = strlen(verbs[i]);
        if (n >= len && !memcmp(text, verbs[i], len)) return 1;
    }
    return 0;
}

/* Reuse the idle statement with this exact text. Otherwise compile it into the
 * least recently used idle slot. SQLite recompiles a kept statement itself
 * after a schema change. */
void *blood_store_prepare(void *handle, const uint8_t *text, size_t n) {
    struct store *s = handle;
    if (!n || n > INT_MAX) return NULL;
    int keep = repeats((const char *)text, n);
    struct statement *slot = NULL;
    for (size_t i = 0; keep && i < KEPT; i++) {
        struct statement *k = &s->kept[i];
        if (k->n == n && !memcmp(k->text, text, n)) {
            /* A nested use of the same text gets its own statement. */
            if (k->busy) { keep = 0; break; }
            k->busy = 1;
            k->used = ++s->clock;
            return k;
        }
        if (!k->busy && (!slot || k->used < slot->used)) slot = k;
    }
    char *copy = keep && slot ? malloc(n) : NULL;
    sqlite3_stmt *stmt = NULL;
    unsigned int flags = copy ? SQLITE_PREPARE_PERSISTENT : 0;
    int32_t before = as_opener(s->who);
    int code = sqlite3_prepare_v3(s->db, (const char *)text, (int)n, flags, &stmt, NULL);
    dev_act_back(before);
    if (code != SQLITE_OK || !stmt) {
        free(copy);
        return NULL;
    }
    s->compiled++;
    if (copy) {
        memcpy(copy, text, n);
        sqlite3_finalize(slot->stmt);
        free(slot->text);
        *slot = (struct statement){.stmt = stmt, .text = copy, .n = n, .used = ++s->clock, .busy = 1, .who = s->who};
        return slot;
    }
    struct statement *once = calloc(1, sizeof *once);
    if (!once) { sqlite3_finalize(stmt); return NULL; }
    once->stmt = stmt;
    once->who = s->who;
    return once;
}

int32_t blood_store_bind(void *handle, int32_t slot, const uint8_t *p, size_t n) {
    if (n > INT_MAX) return SQLITE_TOOBIG;
    return sqlite3_bind_text(((struct statement *)handle)->stmt, slot, n ? (const char *)p : "",
                             (int)n, SQLITE_TRANSIENT);
}

int32_t blood_store_step(void *handle) {
    struct statement *k = handle;
    int32_t before = as_opener(k->who);
    int code = sqlite3_step(k->stmt);
    dev_act_back(before);
    return code;
}

/* Reset ends the read snapshot and releases locks, exactly as finalize does.
 * Clearing the bindings frees the copied text and leaves nothing for the next
 * use to inherit. */
void blood_store_finalize(void *handle) {
    struct statement *k = handle;
    int32_t before = as_opener(k->who);
    if (!k->text) {
        sqlite3_finalize(k->stmt);
        free(k);
    } else {
        sqlite3_reset(k->stmt);
        sqlite3_clear_bindings(k->stmt);
        k->busy = 0;
    }
    dev_act_back(before);
}

int32_t blood_store_columns(void *handle) {
    return sqlite3_column_count(((struct statement *)handle)->stmt);
}

/* Return the length, and copy the text when the caller's storage can hold it.
 * No pointer into SQLite escapes the current step. NULL is distinct from "". */
int32_t blood_store_column(void *handle, int32_t i, uint8_t *out, size_t cap) {
    sqlite3_stmt *stmt = ((struct statement *)handle)->stmt;
    if (sqlite3_column_type(stmt, i) == SQLITE_NULL) return -1;
    const unsigned char *text = sqlite3_column_text(stmt, i);
    if (!text) return -2;
    int n = sqlite3_column_bytes(stmt, i);
    if (n && cap >= (size_t)n) memcpy(out, text, (size_t)n);
    return n;
}
