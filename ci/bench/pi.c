// A stand-in for Pi in RPC mode, the same program for every runner.
//
// It speaks the JSON lines Pi speaks and calls no model. It is C so that thirty
// of them start in a millisecond each and cost next to nothing beside the runner
// being measured. Every line it writes is stamped on CLOCK_MONOTONIC, which the
// hub stand-in reads too, so a delay is one subtraction on one clock.
//
// A turn is described by files in the folder that the prompt names:
//   plan         fragments, nanoseconds between them, fragments per tool call
//   ready-ID     written here once the prompt has been read
//   go-WAVE      written by the driver: when the turns of that wave begin
//   stamps-ID    written here at the end, as 64-bit integers
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <time.h>
#include <unistd.h>

enum { WIDTH = 13, RESULT = 4096 };
static int64_t entered, blocked;
static char *line;
static size_t used, room;

static int64_t now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000LL + t.tv_nsec;
}

static void fail(const char *why) {
    fprintf(stderr, "stand-in pi: %s\n", why);
    exit(9);
}

static void add(const char *text, size_t size) {
    if (used + size > room) {
        room = (used + size) * 2;
        if (!(line = realloc(line, room))) fail("memory");
    }
    memcpy(line + used, text, size);
    used += size;
}

static void say(const char *text) { add(text, strlen(text)); }

// Time spent here is a runner that does not read, so it is kept apart from the
// provider's own lateness.
static void flush_line(void) {
    int64_t from = now();
    for (size_t at = 0; at < used;) {
        ssize_t wrote = write(1, line + at, used - at);
        if (wrote < 0 && errno == EINTR) continue;
        if (wrote < 0) exit(8);
        at += (size_t)wrote;
    }
    used = 0;
    blocked += now() - from;
}

static void until(int64_t when) {
    struct timespec t = {when / 1000000000LL, when % 1000000000LL};
    while (clock_nanosleep(CLOCK_MONOTONIC, TIMER_ABSTIME, &t, NULL) == EINTR) {}
}

static void message(const char *text, size_t size, int calls, int step, const char *stop) {
    char call[160];
    say("{\"role\":\"assistant\",\"content\":[{\"type\":\"text\",\"text\":\"");
    add(text, size);
    say("\"}");
    if (calls) {
        snprintf(call, sizeof call, ",{\"type\":\"toolCall\",\"id\":\"call_%d\",\"name\":\"bash\","
                 "\"arguments\":{\"command\":\"cat notes.md\"}}", step);
        say(call);
    }
    say("],\"api\":\"openai-completions\",\"provider\":\"openrouter\",\"model\":\"moonshotai/kimi-k3\",\"stopReason\":\"");
    say(stop);
    say("\",\"timestamp\":1760400001000");
    if (strcmp(stop, "streaming"))
        say(",\"usage\":{\"input\":120,\"output\":50,\"cacheRead\":40,\"cacheWrite\":0,\"totalTokens\":210}");
    say("}");
}

static void path_in(char *out, size_t size, const char *folder, const char *name, const char *id) {
    if ((size_t)snprintf(out, size, "%s/%s%s", folder, name, id) >= size) fail("a long path");
}

static void leave(const char *path, const void *data, size_t size) {
    char staged[600];
    snprintf(staged, sizeof staged, "%s.part", path);
    FILE *f = fopen(staged, "wb");
    if (!f || fwrite(data, 1, size, f) != size || fclose(f) || rename(staged, path)) fail(path);
}

static void turn(const char *id, const char *folder) {
    int64_t prompted = now(), began = 0, interval = 0;
    char path[512], text[128], wave[8] = "";
    int fragments = 0, every = 0, index = 0;
    path_in(path, sizeof path, folder, "plan", "");
    FILE *f = fopen(path, "r");
    if (!f || fscanf(f, "%d %ld %d", &fragments, &interval, &every) != 3) fail("no plan");
    fclose(f);
    // An ID is wWtNN: the wave, then the turn within it.
    if (sscanf(id, "%7[^t]t%d", wave, &index) != 2 || fragments < 1 || fragments > 100000) fail("a bad turn");
    snprintf(text, sizeof text, "%d %ld %ld\n", getpid(), entered, prompted);
    path_in(path, sizeof path, folder, "ready-", id);
    leave(path, text, strlen(text));
    path_in(path, sizeof path, folder, "go-", wave);
    // A runner that is gone will never read this turn.
    for (pid_t parent = getppid(); parent == getppid();) {
        if ((f = fopen(path, "r"))) {
            int got = fscanf(f, "%ld", &began);
            fclose(f);
            if (got == 1) break;
        }
        until(now() + 10000000);
    }
    if (!began) exit(7);
    // Turns begin a little apart, as they do in life, and never tick together.
    began += index * 10300000LL;

    int tools = every ? (fragments - 1) / every : 0, step = 0;
    size_t count = 6 + (size_t)fragments + 2 * (size_t)tools;
    int64_t *stamps = calloc(count, sizeof *stamps), *emitted = stamps + 6, *controls = emitted + fragments;
    char *reply = malloc((size_t)fragments * WIDTH + 64), result[RESULT + 1];
    if (!stamps || !reply) fail("memory");
    memset(result, 'r', RESULT);
    result[RESULT] = 0;
    size_t size = 0;
    blocked = 0;
    say("{\"type\":\"agent_start\"}\n{\"type\":\"turn_start\"}\n");
    flush_line();
    for (int i = 0; i < fragments; i++) {
        until(began + i * interval);
        if (every && i && i % every == 0) {
            // The step ends with a call. The next one begins without its text.
            say("{\"type\":\"message_end\",\"message\":");
            message(reply, size, 1, step, "toolUse");
            say("}\n");
            flush_line();
            for (int phase = 0; phase < 2; phase++) {
                snprintf(text, sizeof text, "{\"type\":\"tool_execution_%s\",\"toolCallId\":\"call_%d\",\"toolName\":\"read_%d\"",
                         phase ? "end" : "start", step, step);
                say(text);
                if (phase) {
                    say(",\"result\":{\"content\":[{\"type\":\"text\",\"text\":\"");
                    say(result);
                    say("\"}]},\"isError\":false}\n");
                } else say(",\"args\":{\"command\":\"cat notes.md\"}}\n");
                // The call takes half an interval, so its end follows its start
                // and still comes before the next fragment.
                if (phase) until(began + i * interval + interval / 2);
                controls[step * 2 + phase] = now();
                flush_line();
            }
            say("{\"type\":\"turn_end\",\"message\":");
            message(reply, size, 1, step, "toolUse");
            say(",\"toolResults\":[]}\n{\"type\":\"turn_start\"}\n");
            size = 0;
            step++;
            until(began + i * interval + interval * 3 / 4);
            flush_line();
        }
        char piece[WIDTH + 1];
        snprintf(piece, sizeof piece, "%-6s/%05d.", id, i);
        memcpy(reply + size, piece, WIDTH);
        size += WIDTH;
        // Pi repeats the message so far on every update.
        say("{\"type\":\"message_update\",\"message\":");
        message(reply, size, 0, 0, "streaming");
        say(",\"assistantMessageEvent\":{\"type\":\"text_delta\",\"contentIndex\":0,\"delta\":\"");
        say(piece);
        say("\"}}\n");
        emitted[i] = now();
        flush_line();
    }
    say("{\"type\":\"message_end\",\"message\":");
    message(reply, size, 0, 0, "stop");
    say("}\n{\"type\":\"turn_end\",\"message\":");
    message(reply, size, 0, 0, "stop");
    say(",\"toolResults\":[]}\n{\"type\":\"agent_end\"}\n{\"type\":\"agent_settled\"}\n");
    int64_t last = now();
    flush_line();
    struct rusage u;
    getrusage(RUSAGE_SELF, &u);
    stamps[0] = entered;
    stamps[1] = prompted;
    stamps[2] = began;
    stamps[3] = last;
    stamps[4] = blocked;
    stamps[5] = (u.ru_utime.tv_sec + u.ru_stime.tv_sec) * 1000000000LL + (u.ru_utime.tv_usec + u.ru_stime.tv_usec) * 1000LL;
    path_in(path, sizeof path, folder, "stamps-", id);
    leave(path, stamps, count * sizeof *stamps);
    free(stamps);
    free(reply);
}

int main(int argc, char **argv) {
    entered = now();
    for (int i = 1; i < argc; i++) if (!strcmp(argv[i], "--version")) { puts("0.80.1"); return 0; }
    int rpc = 0;
    for (int i = 1; i < argc; i++) if (!strcmp(argv[i], "rpc")) rpc = 1;
    if (!rpc) return 0;
    char *in = NULL;
    size_t capacity = 0;
    while (getline(&in, &capacity, stdin) > 0) {
        // A key inside the prompt has escaped quotes, so these find only real ones.
        char *id = strstr(in, "\"id\":"), *type = strstr(in, "\"type\":\""), command[40] = "", tag[80] = "null";
        if (!type || sscanf(type + 8, "%39[^\"]", command) != 1) fail("a command without a type");
        if (id) sscanf(id + 5, " %79[^,}]", tag);
        say("{\"type\":\"response\",\"id\":");
        say(tag);
        say(",\"command\":\"");
        say(command);
        say("\",\"success\":true}\n");
        flush_line();
        if (!strcmp(command, "abort")) {
            say("{\"type\":\"agent_settled\",\"aborted\":true}\n");
            flush_line();
        }
        if (strcmp(command, "prompt")) continue;
        char *mark = strstr(in, "bench-turn "), turn_id[16], folder[300];
        if (!mark || sscanf(mark, "bench-turn %15s dir=%299[^ \"\\]", turn_id, folder) != 2) fail("an unknown prompt");
        turn(turn_id, folder);
    }
    return 0;
}
