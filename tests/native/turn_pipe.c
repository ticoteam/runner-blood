/* Exercise the real nonblocking writer with a slow reader on the other end.
 * Built only on the disposable Linux parity VM. */
#include "../../src/host.c"
#include <assert.h>

static struct child open_pipe(void) {
    int pipefd[2];
    assert(pipe2(pipefd, O_NONBLOCK | O_CLOEXEC) == 0);
    return (struct child){.input = pipefd[1], .output = pipefd[0]};
}

static void check_turn(size_t n) {
    struct child child = open_pipe();
    char *prompt = malloc(n);
    assert(prompt);
    memset(prompt, 'p', n);
    live.active = 1;
    assert(dev_turn_frame(&child, prompt, n) == 0);
    assert(child.sent && child.sent < child.length);
    /* Only the unsent prefix counts against the queue limit. */
    assert(dev_turn_frame(&child, "steer", 5) == 0);
    dev_signal(&child, 0);
    assert(dev_turn_frame(&child, "late", 4) == -1);
    uint8_t bytes[3072];
    size_t total = 0;
    static const char suffix[] = "\nsteer\n";
    for (;;) {
        int got = dev_read(&child, bytes, sizeof bytes);
        if (got < 0) break;
        assert(got > 0);
        for (int i = 0; i < got; ++i, ++total) {
            assert(total < n + sizeof suffix - 1);
            assert(bytes[i] == (total < n ? 'p' : suffix[total - n]));
        }
    }
    assert(total == n + sizeof suffix - 1 && child.input == -1);
    if (n > 5000000) assert(!child.pending);
    free(child.pending);
    free(prompt);
    close_fd(&child.output);
}

int main(void) {
    for (size_t n = 3999998; n <= 4000001; ++n) check_turn(n);
    check_turn(10000000);
    struct child child = open_pipe();
    size_t limit = 128u * 1024 * 1024;
    check_turn(limit - 1); /* include the trailing newline at the exact limit */
    char *large = calloc(limit, 1);
    assert(large);
    live.active = 0;
    assert(dev_turn_frame(&child, large, 4000000) == -1);
    live.active = 1;
    assert(dev_frame(&child, large, 4000000) == -1);
    assert(dev_turn_frame(&child, large, limit) == -2);
    assert(!child.pending && !child.length);
    signal(SIGPIPE, SIG_IGN);
    close_fd(&child.output);
    assert(dev_turn_frame(&child, "closed", 6) == -1);
    free(large);
    free(child.pending);
    close_fd(&child.input);
    puts("PASS turn pipe limits, order, close after drain and closed reader");
    return 0;
}
