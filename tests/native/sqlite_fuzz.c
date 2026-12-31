/* Bytes in and out of src/storage/sqlite.c, and the order in which it keeps and frees statements. */
#include "../../src/storage/sqlite.c"
#include "feed.h"

int32_t dev_act_now(void) { return 0; }
void dev_act_back(int32_t before) { (void)before; }

static struct store *db;

static void run(const char *text) {
    void *s = blood_store_prepare(db, (const uint8_t *)text, strlen(text));
    CHECK(s && blood_store_step(s) == SQLITE_DONE);
    blood_store_finalize(s);
}

int LLVMFuzzerInitialize(int *count, char ***words) {
    (void)count; (void)words;
    own_folder();
    db = blood_store_open((const uint8_t *)"store", 5, 0);
    CHECK(db);
    run("CREATE TABLE t (id INTEGER PRIMARY KEY, text TEXT) STRICT");
    return 0;
}

int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size) {
    struct feed f = {data, size};
    uint8_t which = next_byte(&f);
    if (which % 3 == 0) {
        /* Any text comes back as it went in. */
        size_t n;
        char *text = part(&f, &n);
        static const char put[] = "INSERT OR REPLACE INTO t VALUES (1, ?)", get[] = "SELECT text FROM t WHERE id = 1";
        void *s = blood_store_prepare(db, (const uint8_t *)put, sizeof put - 1);
        CHECK(s && !blood_store_bind(s, 1, (const uint8_t *)text, n) && blood_store_step(s) == SQLITE_DONE);
        blood_store_finalize(s);
        s = blood_store_prepare(db, (const uint8_t *)get, sizeof get - 1);
        CHECK(s && blood_store_step(s) == SQLITE_ROW && blood_store_columns(s) == 1);
        uint8_t *out = malloc(n);
        CHECK(blood_store_column(s, 0, out, n ? n - 1 : 0) == (int32_t)n);
        CHECK(blood_store_column(s, 0, out, n) == (int32_t)n && !memcmp(out, text, n));
        blood_store_finalize(s);
        free(out);
        free(text);
    } else if (which % 3 == 1) {
        /* More texts than places to keep them, several in use at a time. */
        void *open[12] = {0};
        while (f.n) {
            uint8_t step = next_byte(&f);
            int at = step % 12;
            if (open[at]) {
                blood_store_finalize(open[at]);
                open[at] = NULL;
                continue;
            }
            char text[40];
            int n = snprintf(text, sizeof text, "%s %d", step & 128 ? "SELECT" : " SELECT", next_byte(&f) % 40);
            char *exact = copied(text, (size_t)n);
            open[at] = blood_store_prepare(db, (const uint8_t *)exact, (size_t)n);
            free(exact);
            CHECK(open[at] && blood_store_step(open[at]) == SQLITE_ROW);
        }
        for (int i = 0; i < 12; ++i) if (open[i]) blood_store_finalize(open[i]);
    } else {
        /* A provider's own snapshot: name and first bytes. */
        size_t n, m;
        char *name = part(&f, &n), *head = part(&f, &m);
        repeats(name, n);
        void *seen = blood_store_open((const uint8_t *)name, n, 2);
        if (seen) blood_store_close(seen);
        static const char good[] = "synthetic-acp-01234567-89ab-cdef-0123-456789abcdef.db";
        FILE *file = fopen(good, "w");
        CHECK(file && fwrite(head, 1, m, file) == m && !fclose(file));
        seen = blood_store_open((const uint8_t *)good, sizeof good - 1, 2);
        if (seen) blood_store_close(seen);
        free(name);
        free(head);
    }
    return 0;
}
