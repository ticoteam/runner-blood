/* SQLite's transient binding and variable-length columns need an ABI that
 * works with Blood's borrowed slices. No SQL or runner policy crosses here. */
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _POSIX_C_SOURCE 200809L
#endif
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <sqlite3.h>

void *blood_store_open(const uint8_t *path, size_t n, int32_t readonly) {
    if (!n || n > INT_MAX || memchr(path, 0, n)) return NULL;
    char *name = malloc(n + 1);
    if (!name) return NULL;
    memcpy(name, path, n);
    name[n] = 0;
    sqlite3 *db = NULL;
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
    if (sqlite3_open_v2(name, &db, flags, NULL) != SQLITE_OK) {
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
done:
    free(name);
    return db;
}

void blood_store_close(void *db) { sqlite3_close_v2(db); }

void *blood_store_prepare(void *db, const uint8_t *text, size_t n) {
    sqlite3_stmt *stmt = NULL;
    if (n > INT_MAX || sqlite3_prepare_v2(db, (const char *)text, (int)n,
                                        &stmt, NULL) != SQLITE_OK) return NULL;
    return stmt;
}

int32_t blood_store_bind(void *stmt, int32_t slot, const uint8_t *p, size_t n) {
    if (n > INT_MAX) return SQLITE_TOOBIG;
    return sqlite3_bind_text(stmt, slot, n ? (const char *)p : "", (int)n, SQLITE_TRANSIENT);
}

int32_t blood_store_step(void *stmt) { return sqlite3_step(stmt); }
void blood_store_finalize(void *stmt) { sqlite3_finalize(stmt); }
int32_t blood_store_columns(void *stmt) { return sqlite3_column_count(stmt); }

/* Query a length, then copy into exactly that much caller-owned storage.
 * No pointer into SQLite escapes the current step. NULL is distinct from "". */
int32_t blood_store_column(void *stmt, int32_t i, uint8_t *out, size_t cap) {
    if (sqlite3_column_type(stmt, i) == SQLITE_NULL) return -1;
    const unsigned char *text = sqlite3_column_text(stmt, i);
    if (!text) return -2;
    int n = sqlite3_column_bytes(stmt, i);
    if (n && cap >= (size_t)n) memcpy(out, text, (size_t)n);
    return n;
}
