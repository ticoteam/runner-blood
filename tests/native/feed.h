/* Cuts one fuzz input into parts. Each part is a heap copy of its exact size,
 * so AddressSanitizer catches a read one byte past any argument. */
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

struct feed { const uint8_t *p; size_t n; };

#define CHECK(what) do { if (!(what)) { fprintf(stderr, "broken promise: %s\n", #what); abort(); } } while (0)

static uint8_t next_byte(struct feed *f) {
    if (!f->n) return 0;
    --f->n;
    return *f->p++;
}

static char *copied(const void *from, size_t n) {
    char *copy = malloc(n);
    CHECK(copy || !n);
    if (n) memcpy(copy, from, n);
    return copy;
}

/* Up to the next 0xff, which ends a part and belongs to none. */
static char *part(struct feed *f, size_t *n) {
    const uint8_t *end = f->n ? memchr(f->p, 0xff, f->n) : NULL;
    *n = end ? (size_t)(end - f->p) : f->n;
    char *copy = copied(f->p, *n);
    f->p += *n + (end != NULL);
    f->n -= *n + (end != NULL);
    return copy;
}

/* An empty private folder of this process. Relative names lead nowhere else. */
static void own_folder(void) {
    char name[] = "/tmp/runner-fuzz-XXXXXX";
    CHECK(mkdtemp(name) && !chdir(name));
    signal(SIGPIPE, SIG_IGN);
}
