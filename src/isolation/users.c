/* A user of its own for every bot, on a Linux computer whose runner is root.
 *
 * The state folder holds users/BOT and the projects folder .bots/BOT. Both
 * belong to the bot's user. The file bot-users beside them keeps every number
 * that was ever given out, so one whose folders were deleted never becomes
 * another bot's, and what its owner left elsewhere stays out of reach. While
 * the runner works for one bot it acts as that user: the kernel then checks its
 * own file work against the bot's rights, every relative path lies below
 * users/BOT, and every command it starts becomes that user for good. Only the
 * file identity changes, so a bot can never signal the
 * runner, and the runner can always return.
 *
 * Tico's Docker image starts its runner as a user without root's number that
 * holds five of its privileges. There all bots share one user, their checkouts
 * and their home, as they did under the runner this one replaces. Only a turn
 * on Tico's own models or on Pi has a user of its own, .tico-BOT, in the same
 * group. What keeps that one out of other checkouts is a group for each of
 * them: only their owner and the turns that work there get in. */
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#else
#define _GNU_SOURCE
#endif
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <unistd.h>
#ifdef __linux__
#include <ctype.h>
#include <dirent.h>
#include <fcntl.h>
#include <grp.h>
#include <pwd.h>
#include <signal.h>
#include <sys/file.h>
#include <sys/fsuid.h>
#include <linux/capability.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#endif

enum { RUNNER = 0, NOBODY = 1, FIRST_BOT = 2, NAME = 128, NO_USER = 65534, GROUPS = 32, FIRST_GROUP = 30000, LAST_GROUP = 59999 };

int dev_users_become(uint32_t uid);
int32_t dev_users_on(void);
uint32_t dev_users_acting(void);
int dev_users_foreign(uint32_t owner);
void dev_users_thread(void);
int32_t dev_users_private(void);
uint32_t dev_users_group(void);
int dev_leave_root(uint32_t uid, uint32_t gid, const gid_t *more, size_t count);
void dev_users_last(void);

#ifdef __linux__
struct user { char name[NAME + 1]; uid_t uid; int kept; size_t held; gid_t groups[GROUPS]; };
struct root { gid_t gid; char *path; };
static struct {
    int on, guest, state, folders, homes, acting, book;
    off_t written;
    uid_t first, last, highest, me, shared;
    gid_t group;
    uint32_t full;
    char root[PATH_MAX], projects[PATH_MAX], problem[PATH_MAX + 256];
    struct user *list;
    size_t count;
    struct root *roots;
    size_t gated;
    gid_t newest;
} users = {.state = -1, .folders = -1, .homes = -1, .book = -1};

#define PROBLEM(...) (snprintf(users.problem, sizeof users.problem, __VA_ARGS__), 0)

/* 1 with a user for every bot, 2 where they share one. */
int32_t dev_users_on(void) { return users.on; }

static gid_t group_of(uid_t uid) { return users.shared ? users.group : uid; }

/* What the runner may do now. Root loses its rights over files with its file
 * identity. Any other user keeps them, so they are put down by hand. */
static int privileges(uint32_t set) {
    struct __user_cap_header_struct header = {_LINUX_CAPABILITY_VERSION_3, 0};
    struct __user_cap_data_struct data[_LINUX_CAPABILITY_U32S_3];
    if (syscall(SYS_capget, &header, data)) return 0;
    data[0].effective = set;
    return !syscall(SYS_capset, &header, data);
}
static const uint32_t FILES = 1u << CAP_CHOWN | 1u << CAP_DAC_OVERRIDE;
/* What a runner that is root holds over files besides. */
static const uint32_t MORE_FILES = 1u << CAP_DAC_READ_SEARCH | 1u << CAP_FOWNER | 1u << CAP_FSETID | 1u << CAP_LINUX_IMMUTABLE | 1u << CAP_MKNOD;

/* Of this thread alone, as the file identity is. The library's own call would
 * change every thread. */
static int in_groups(const gid_t *groups, size_t count) { return !syscall(SYS_setgroups, count, groups); }

/* The user whose rights hold now: 0 for the runner. */
uint32_t dev_users_acting(void) {
    if (users.acting >= FIRST_BOT) return users.list[users.acting - FIRST_BOT].uid;
    return users.acting == NOBODY ? NO_USER : 0;
}

/* True for something the runner may not use as itself, because a bot owns it. */
int dev_users_foreign(uint32_t owner) { 
    return users.on && ((owner >= users.first && owner <= users.last) || (users.shared && owner == users.shared));
}

uint32_t dev_users_me(void) { return geteuid(); }

/* 1 while the runner acts for a user that no other bot has. */
int32_t dev_users_private(void) { return users.acting >= FIRST_BOT && users.list[users.acting - FIRST_BOT].uid != users.shared; }

/* A new thread copies the identity of the moment it was made in. */
void dev_users_thread(void) {
    if (!users.on) return;
    if (users.shared && (!privileges(users.full) || !in_groups(NULL, 0))) abort();
    setfsuid(users.me);
    setfsgid(group_of(users.me));
}

static int plain_name(const char *name) {
    size_t n = strlen(name);
    if (!n || n > NAME) return 0;
    /* The runner's own names. The hub has no bot whose name starts with a dot. */
    if (*name == '.' && strcmp(name, ".check") && strcmp(name, ".browser") && strcmp(name, ".prompts") && strcmp(name, ".tools") && strncmp(name, ".tico-", 6) && strncmp(name, ".job-", 5)) return 0;
    return strspn(name, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789._-") == n;
}

static void act_as(int who) {
    if (who == users.acting) return;
    if (users.shared && (!privileges(users.full) || !in_groups(NULL, 0))) abort();
    setfsuid(users.me);
    setfsgid(group_of(users.me));
    uid_t uid = users.me;
    int ok = 1;
    if (who == RUNNER) ok = !fchdir(users.state);
    else if (who >= FIRST_BOT) {
        const struct user *user = &users.list[who - FIRST_BOT];
        struct stat info;
        int dir = openat(users.folders, user->name, O_PATH | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        uid = user->uid;
        ok = dir >= 0 && !fstat(dir, &info) && info.st_uid == uid && !(info.st_mode & (users.shared ? 066 : 077)) && !fchdir(dir);
        if (dir >= 0) close(dir);
        if (!ok) PROBLEM("its folder %s/users/%s is not its own any more", users.root, user->name);
    }
    if (who == NOBODY || (!ok && who >= FIRST_BOT)) {
        who = NOBODY;
        uid = NO_USER;
        ok = !chdir("/");
    }
    gid_t gid = who == NOBODY ? NO_USER : group_of(uid);
    setfsgid(gid);
    setfsuid(uid);
    if (users.shared && who >= FIRST_BOT) ok = in_groups(users.list[who - FIRST_BOT].groups, users.list[who - FIRST_BOT].held) && ok;
    if (users.shared && who != RUNNER) ok = privileges(users.full & ~(FILES | MORE_FILES)) && ok;
    /* Going on with the wrong rights is the one thing that may not happen. */
    if (!ok || (uid_t)setfsuid((uid_t)-1) != uid || (gid_t)setfsgid((gid_t)-1) != gid) abort();
    users.acting = who;
}

/* The runner itself again, in a process that is about to die. It may be called
 * from a signal handler: every call here goes to the kernel alone. */
void dev_users_last(void) {
    if (!users.on || users.acting == RUNNER) return;
    if (users.shared) (void)!privileges(users.full);
    setfsuid(users.me);
    setfsgid(group_of(users.me));
    (void)!fchdir(users.state);
}

static int known(const char *name) {
    for (size_t i = 0; i < users.count; ++i) if (!strcmp(users.list[i].name, name)) return (int)i;
    return -1;
}

static int add(const char *name, uid_t uid) {
    for (size_t i = 0; i < users.count; ++i)
        if (users.list[i].uid == uid && uid != users.shared) return PROBLEM("the bots %s and %s have the same user %u", users.list[i].name, name, uid);
    struct user *list = realloc(users.list, (users.count + 1) * sizeof *list);
    if (!list) return PROBLEM("there is no memory left");
    users.list = list;
    snprintf(list[users.count].name, sizeof list->name, "%s", name);
    list[users.count].kept = 0;
    list[users.count].held = 0;
    list[users.count++].uid = uid;
    if (uid != users.shared && uid > users.highest) users.highest = uid;
    return 1;
}

/* Puts a number on the disk before anything can belong to it. A line cut short
 * by a full disk is taken back, so that the next one starts on its own. */
static int keep_number(struct user *user) {
    char line[NAME + 16];
    if (user->kept) return 1;
    if (user->uid == users.shared) return 1;
    int n = snprintf(line, sizeof line, "%u %s\n", user->uid, user->name);
    if (users.book < 0) return PROBLEM("%s/bot-users cannot be used", users.root);
    if (write(users.book, line, (size_t)n) != n || fsync(users.book)) {
        int why = errno;
        if (ftruncate(users.book, users.written)) { close(users.book); users.book = -1; }
        return PROBLEM("%s/bot-users could not be written (%s)", users.root, strerror(why));
    }
    users.written += n;
    return user->kept = 1;
}

/* Every number given out so far. Only the runner itself writes it. */
static int read_book(void) {
    int flags = O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK, made = 0;
    char line[NAME + 32];
    struct stat info;
    int fd = openat(users.state, "bot-users", users.guest ? O_RDONLY | flags : O_RDWR | O_APPEND | flags);
    if (fd < 0 && errno == ENOENT && !users.guest) {
        fd = openat(users.state, "bot-users", O_RDWR | O_APPEND | O_CREAT | O_EXCL | flags, 0600);
        made = fd >= 0 && !fsync(users.state);
        if (!made && fd >= 0) { close(fd); fd = -1; }
    }
    if (fd < 0 || fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_uid != users.me || info.st_nlink != 1) {
        if (fd >= 0) close(fd);
        return PROBLEM("%s/bot-users, where the numbers of the bots are kept, cannot be used", users.root);
    }
    int copy = dup(fd), ok = copy >= 0;
    FILE *file = ok ? fdopen(copy, "r") : NULL;
    if (!file && copy >= 0) close(copy);
    ok = file != NULL;
    while (ok && fgets(line, sizeof line, file)) {
        char *end = strchr(line, '\n'), *name;
        /* The power failed while this was written. Nobody has the number yet. */
        if (!end && feof(file) && strlen(line) < sizeof line - 1) break;
        users.written += (off_t)strlen(line);
        if (end) *end = 0;
        unsigned long long number = strtoull(line, &name, 10);
        ok = end && isdigit((unsigned char)*line) && *name == ' ' && number >= 1000 && number <= INT32_MAX && plain_name(++name);
        /* A number of an earlier range stays its bot's, and is not used here. */
        if (!ok || number < users.first || number > users.last) continue;
        int at = known(name);
        if (at < 0) ok = add(name, (uid_t)number);
        else {
            for (size_t i = 0; ok && i < users.count; ++i) ok = (int)i == at || users.list[i].uid != number;
            users.list[at].uid = (uid_t)number;
            if (number > users.highest) users.highest = (uid_t)number;
        }
        if (ok) users.list[known(name)].kept = 1;
    }
    if (file) { ok = ok && !ferror(file); fclose(file); }
    if (ok && !users.guest) ok = !ftruncate(fd, users.written);
    if (!ok || users.guest) close(fd); else users.book = fd;
    return ok ? 1 : PROBLEM("%s/bot-users is damaged; without it a bot could get a user number that another one had", users.root);
}

/* One private folder of this user. A runner that stopped in between leaves
 * one that is still its own, which nobody has written in. */
static int give(int parent, const char *name, uid_t uid) {
    struct stat info;
    if (mkdirat(parent, name, 0700) && errno != EEXIST) return 0;
    int dir = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    int ok = dir >= 0 && !fstat(dir, &info);
    /* A turn that changes its model may pass through to what it was given. */
    if (users.shared) ok = ok && (info.st_uid == uid || (info.st_uid == users.me && !fchmod(dir, 0711) && !fchown(dir, uid, users.group)));
    else ok = ok && (info.st_uid == uid || (!info.st_uid && !fchown(dir, uid, uid))) && (!(info.st_mode & 077) || !fchmod(dir, 0700));
    if (dir >= 0) close(dir);
    return ok;
}

/* Called as the runner. */
static int make_user(const char *name) {
    int at = known(name);
    if (at < 0) {
        /* Two processes that each took the next number would share it. */
        if (users.guest) return PROBLEM("%s has no user yet, and only the runner gives one", name), -1;
        int own = !users.shared || (*name == '.' && strcmp(name, ".check"));
        uid_t uid = !own ? users.shared : users.highest ? users.highest + 1 : users.first;
        if (own && uid > users.last) return PROBLEM("every user number of TICO_RUNNER_BOT_UIDS is taken"), -1;
        if (!add(name, uid)) return -1;
        at = (int)users.count - 1;
    }
    uid_t uid = users.list[at].uid;
    if (!users.guest && !keep_number(&users.list[at])) return -1;
    if (!give(users.folders, name, uid)) return PROBLEM("%s/users/%s could not be made (%s)", users.root, name, strerror(errno)), -1;
    if (!users.shared && *name != '.' && !give(users.homes, name, uid))
        return PROBLEM("%s/.bots/%s could not be made (%s)", users.projects, name, strerror(errno)), -1;
    return at;
}

/* From here on the runner works for this bot, or for itself when none is
 * named. Without a user for the bot it can touch and start nothing. Returns
 * whom it worked for, for dev_act_back. */
int32_t dev_act(const char *bot, size_t n) {
    int before = users.acting;
    if (!users.on) return 0;
    if (!n) { act_as(RUNNER); return before; }
    char name[NAME + 1] = "";
    if (n <= NAME && !memchr(bot, 0, n)) memcpy(name, bot, n);
    int at = users.acting >= FIRST_BOT ? users.acting - FIRST_BOT : -1;
    if (at >= 0 && !strcmp(users.list[at].name, name)) return before;
    at = -1;
    act_as(RUNNER);
    if (plain_name(name)) at = make_user(name);
    else PROBLEM("its name cannot be a folder's");
    act_as(at < 0 ? NOBODY : at + FIRST_BOT);
    return before;
}

void dev_act_back(int32_t before) { if (users.on && before >= 0 && (size_t)before < users.count + FIRST_BOT) act_as(before); }

/* Whom the runner works for now, to have it again in dev_act_back. */
int32_t dev_act_now(void) { return users.acting; }

/* The user of one bot, or 0. */
uint32_t dev_users_number(const char *bot, size_t n) {
    for (size_t i = 0; i < users.count; ++i)
        if (strlen(users.list[i].name) == n && !memcmp(users.list[i].name, bot, n)) return users.list[i].uid;
    return 0;
}

/* The bots that have a user already, one at a time. 0 after the last one, and
 * 2 for one that has no folder any more, whom the runner does not act for. */
int32_t dev_act_next(uint64_t at) {
    struct stat info;
    if (!users.on || at >= users.count) return 0;
    if (fstatat(users.folders, users.list[at].name, &info, AT_SYMLINK_NOFOLLOW)) { act_as(RUNNER); return 2; }
    act_as((int)at + FIRST_BOT);
    return 1;
}

static uint64_t put(char *out, size_t cap, const char *text) {
    size_t n = strlen(text);
    if (n > cap) return 0;
    memcpy(out, text, n);
    return n;
}

uint64_t dev_users_problem(char *out, size_t cap) { return put(out, cap, users.problem); }

/* 0 the home and 1 the temporary folder of the bot the runner acts for. The
 * bot may have removed either. */
uint64_t dev_users_place(int32_t which, char *out, size_t cap) {
    char path[PATH_MAX + 160];
    if (users.acting < FIRST_BOT) return 0;
    if (!which && !dev_users_private() && users.shared) return put(out, cap, getenv("HOME") ? getenv("HOME") : "");
    const char *leaf = which ? "tmp" : "home";
    (void)!mkdir(leaf, 0700);
    int n = snprintf(path, sizeof path, "%s/users/%s/%s", users.root, users.list[users.acting - FIRST_BOT].name, leaf);
    return n > 0 && (size_t)n < sizeof path ? put(out, cap, path) : 0;
}

/* The groups of the checkouts that the user of now may enter, "30001,30002".
 * They hold until others are named for this user. */
void dev_users_enter(const char *list, size_t n) {
    char text[GROUPS * 12], *rest = text, *word;
    if (!users.shared || !dev_users_private() || n >= sizeof text) return;
    memcpy(text, list, n);
    text[n] = 0;
    struct user *user = &users.list[users.acting - FIRST_BOT];
    user->held = 0;
    while ((word = strsep(&rest, ",")) && user->held < GROUPS) {
        unsigned long number = strtoul(word, NULL, 10);
        if (number >= FIRST_GROUP && number <= LAST_GROUP) user->groups[user->held++] = (gid_t)number;
    }
    if (!in_groups(user->groups, user->held)) abort();
}

/* All groups of a command for the user of now, its own first. "0" where each
 * user has a group with its number. */
uint64_t dev_users_groups(char *out, size_t cap) {
    char text[(GROUPS + 1) * 12];
    size_t used = (size_t)snprintf(text, sizeof text, "%u", dev_users_group());
    if (users.shared && users.acting >= FIRST_BOT) {
        const struct user *user = &users.list[users.acting - FIRST_BOT];
        for (size_t i = 0; i < user->held; ++i) used += (size_t)snprintf(text + used, sizeof text - used, ",%u", user->groups[i]);
    }
    return put(out, cap, text);
}

/* What a command of this program was told to have besides its own. */
static struct { size_t count; gid_t list[GROUPS]; } told;

/* Leaves root for good, in a child that is about to start a command. The end
 * of the runner still ends it, which a change of user would undo. */
int dev_users_become(uint32_t uid) {
    pid_t parent = getppid();
    const gid_t *more = told.list;
    size_t count = told.count;
    if (users.acting >= FIRST_BOT && users.list[users.acting - FIRST_BOT].uid == uid) {
        more = users.list[users.acting - FIRST_BOT].groups;
        count = users.list[users.acting - FIRST_BOT].held;
    }
    /* What bots that share their checkouts write stays the group's to change. */
    if (users.shared) umask(002);
    return dev_leave_root(uid, group_of(uid), more, count) && !prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) &&
        !prctl(PR_SET_PDEATHSIG, SIGKILL) && getppid() == parent;
}

/* Replaces this process with a program that runs as this user for good. The
 * words end with a zero byte each. The first of the groups is the one bots
 * share, or 0. Returns only when it cannot. */
int32_t dev_users_exec(uint64_t uid, const char *groups, size_t gn, const char *words, size_t n) {
    char *argv[256], *copy, list[(GROUPS + 1) * 12], *rest = list, *word;
    if (!gn || gn >= sizeof list) return 0;
    memcpy(list, groups, gn);
    list[gn] = 0;
    unsigned long shared = strtoul(strsep(&rest, ","), NULL, 10);
    if (shared > INT32_MAX) return 0;
    while ((word = strsep(&rest, ",")) && told.count < GROUPS) {
        unsigned long number = strtoul(word, NULL, 10);
        if (number < FIRST_GROUP || number > LAST_GROUP) return 0;
        told.list[told.count++] = (gid_t)number;
    }
    size_t count = 0;
    if (uid < 1000 || uid > INT32_MAX || uid == NO_USER || !n || words[n - 1] || *words != '/' || !(copy = malloc(n))) return 0;
    memcpy(copy, words, n);
    for (size_t at = 0; at < n; at += strlen(copy + at) + 1) {
        if (count == sizeof argv / sizeof *argv - 1) return 0;
        argv[count++] = copy + at;
    }
    argv[count] = NULL;
    if (shared) { users.shared = (uid_t)uid; users.group = (gid_t)shared; }
    if (!dev_users_become((uint32_t)uid)) return 0;
    execv(argv[0], argv);
    return 0;
}

static int others_left(uid_t uid) {
    int found = 0;
    DIR *dir = opendir("/proc");
    if (!dir) return 1;
    struct dirent *entry;
    while (!found && (entry = readdir(dir))) {
        char path[64], line[256], state = 0;
        unsigned int real = 0, effective = 0, saved = 0;
        if (!isdigit((unsigned char)*entry->d_name) || strlen(entry->d_name) > 10) continue;
        snprintf(path, sizeof path, "/proc/%.10s/status", entry->d_name);
        FILE *file = fopen(path, "re");
        while (file && fgets(line, sizeof line, file)) {
            if (!strncmp(line, "State:", 6)) sscanf(line + 6, " %c", &state);
            if (!strncmp(line, "Uid:", 4)) { sscanf(line + 4, "%u %u %u", &real, &effective, &saved); break; }
        }
        if (file) fclose(file);
        found = (real == uid || effective == uid || saved == uid) && state != 'Z' && state != 'X';
    }
    closedir(dir);
    return found;
}

/* Ends every process of the user the runner acts for, whatever it hides.
 * 1 once none is left. */
int32_t dev_users_end(void) {
    uid_t uid = dev_users_acting();
    if (users.acting < FIRST_BOT) return 0;
    for (int i = 0; i < 200; ++i) {
        /* First the signal, which reaches all of them at once, and then the
         * look, which a program that keeps forking could slip past. */
        pid_t pid = fork();
        if (!pid) _exit(dev_leave_root(uid, group_of(uid), NULL, 0) && !kill(-1, SIGKILL) ? 0 : 1);
        while (pid > 0 && waitpid(pid, NULL, 0) < 0 && errno == EINTR) {}
        if (!others_left(uid)) return 1;
        usleep(20000);
    }
    return 0;
}

/* The group that a command for the user of now runs in, or 0 where each has
 * its own. */
uint32_t dev_users_group(void) { return users.shared ? users.group : 0; }

/* Lets the group use what one user has in a tree, and may give that to another
 * user. An entry that is swapped meanwhile is looked at again by its
 * descriptor, and only what this user has is ever changed. */
static int checkout_at(int parent, const char *name) {
    char git[PATH_MAX + 8];
    struct stat info;
    snprintf(git, sizeof git, "%s/.git", name);
    return !fstatat(parent, git, &info, AT_SYMLINK_NOFOLLOW);
}

/* Without a group nothing is opened to anyone. */
static void tend(int parent, const char *name, uid_t from, uid_t to, gid_t group, dev_t device, unsigned depth) {
    struct stat info;
    int entry = openat(parent, name, O_PATH | O_NOFOLLOW | O_CLOEXEC);
    if (entry < 0 || fstat(entry, &info) || info.st_dev != device || depth > 128) { if (entry >= 0) close(entry); return; }
    int folder = S_ISDIR(info.st_mode);
    mode_t mode = info.st_mode & 0777, open_to = mode | 0060 | (mode & 0111 || folder ? 0010 : 0);
    /* A checkout is opened only together with a group of its own, in gate. */
    if (!group) open_to = mode;
    else if (!depth && folder && checkout_at(parent, name)) open_to = info.st_gid >= FIRST_GROUP && info.st_gid <= LAST_GROUP ? 0770 : 0700;
    if (info.st_uid == from) {
        if ((folder || S_ISREG(info.st_mode)) && mode != open_to) {
            struct stat again;
            uid_t before = (uid_t)setfsuid(from);
            int fd = openat(parent, name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC);
            if (fd >= 0 && !fstat(fd, &again) && again.st_ino == info.st_ino && again.st_dev == device) (void)!fchmod(fd, open_to);
            if (fd >= 0) close(fd);
            setfsuid(before);
        }
        if (to != from) (void)!fchownat(entry, "", to, group ? group : (gid_t)-1, AT_EMPTY_PATH);
    }
    close(entry);
    int fd = folder ? openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC) : -1;
    DIR *dir = fd < 0 ? NULL : fdopendir(fd);
    if (!dir) { if (fd >= 0) close(fd); return; }
    struct dirent *item;
    while ((item = readdir(dir)))
        if (strcmp(item->d_name, ".") && strcmp(item->d_name, "..")) tend(dirfd(dir), item->d_name, from, to, group, device, depth + 1);
    closedir(dir);
}

/* A child of the runner gives what one user made in a tree to another. */
int32_t dev_users_hand(const char *path, size_t n, uint64_t from, uint64_t to, uint64_t group) {
    char name[PATH_MAX];
    struct stat info;
    if (!n || n >= sizeof name || *path != '/' || memchr(path, 0, n) || !from || !to || from > INT32_MAX || to > INT32_MAX || group > INT32_MAX) return 0;
    memcpy(name, path, n);
    name[n] = 0;
    if (lstat(name, &info) || !S_ISDIR(info.st_mode)) return 0;
    tend(AT_FDCWD, name, (uid_t)from, (uid_t)to, (gid_t)group, info.st_dev, 0);
    return 1;
}

/* Lets the other users of the image pass through a folder of the user of now,
 * to what they were given in it. None of them can list it. */
int32_t dev_users_pass(const char *path, size_t n) {
    char name[PATH_MAX];
    if (!users.shared) return 1;
    if (!n || n >= sizeof name || memchr(path, 0, n)) return 0;
    memcpy(name, path, n);
    name[n] = 0;
    int dir = open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    int ok = dir >= 0 && !fchmod(dir, 0711);
    if (dir >= 0) close(dir);
    return ok;
}

/* ---- The logins of a profile ---- */

static int runners(const struct stat *info) { return !info->st_uid || info->st_uid == geteuid(); }

static void give_all(int parent, const char *name, uid_t uid, gid_t gid, dev_t device, unsigned depth) {
    struct stat info;
    int entry = openat(parent, name, O_PATH | O_NOFOLLOW | O_CLOEXEC);
    if (entry < 0 || fstat(entry, &info) || info.st_dev != device || depth > 128) { if (entry >= 0) close(entry); return; }
    int fd = S_ISDIR(info.st_mode) ? openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC) : -1;
    DIR *dir = fd < 0 ? NULL : fdopendir(fd);
    struct dirent *item;
    while (dir && (item = readdir(dir)))
        if (strcmp(item->d_name, ".") && strcmp(item->d_name, "..")) give_all(dirfd(dir), item->d_name, uid, gid, device, depth + 1);
    if (dir) closedir(dir); else if (fd >= 0) close(fd);
    (void)!fchownat(entry, "", uid, gid, AT_EMPTY_PATH);
    close(entry);
}

/* Gives the logins in PROFILES/NAME to the agents' user. The folder itself
 * stays the runner's, and others only pass through. A home is closed to the
 * agents until all in it is theirs, because it goes last. One that is theirs
 * is never looked through again: they could have put anything there. A person
 * may have made all this as root. */
int32_t dev_users_home(const char *path, size_t n, uint64_t uid, uint64_t gid) {
    static const char *const homes[] = {"codex", "claude"};
    char name[PATH_MAX];
    struct stat info;
    if (!n || n >= sizeof name || *path != '/' || memchr(path, 0, n) || uid < 1000 || uid > INT32_MAX || !gid || gid > INT32_MAX) return 0;
    memcpy(name, path, n);
    name[n] = 0;
    char *leaf = strrchr(name, '/');
    *leaf++ = 0;
    int above = open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    int folder = above < 0 || !*leaf ? -1 : openat(above, leaf, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    int ok = folder >= 0, ours = ok;
    for (int i = 0; ok && i < 2; ++i) {
        int dir = i ? folder : above;
        ok = !fstat(dir, &info);
        if (!ok || !runners(&info)) { ours = 0; continue; }
        if (info.st_uid != geteuid()) ok = !fchown(dir, geteuid(), (gid_t)-1);
        if (ok && (info.st_mode & 0777) != 0711) ok = !fchmod(dir, 0711);
    }
    for (int i = 0; ok && i < 2; ++i) {
        if (ours) (void)!mkdirat(folder, homes[i], 0700);
        ok = !fstatat(folder, homes[i], &info, AT_SYMLINK_NOFOLLOW) && S_ISDIR(info.st_mode);
        if (!ok || info.st_uid == uid) continue;
        if (ours && runners(&info)) give_all(folder, homes[i], (uid_t)uid, (gid_t)gid, info.st_dev, 0);
        ok = !fstatat(folder, homes[i], &info, AT_SYMLINK_NOFOLLOW) && info.st_uid == uid;
    }
    if (folder >= 0) close(folder);
    if (above >= 0) close(above);
    return ok;
}

/* Whose a folder is: the user's number, and the group's in the lower half. */
uint64_t dev_users_owner(const char *path, size_t n) {
    char name[PATH_MAX];
    struct stat info;
    if (!n || n >= sizeof name || memchr(path, 0, n)) return 0;
    memcpy(name, path, n);
    name[n] = 0;
    return lstat(name, &info) || !S_ISDIR(info.st_mode) ? 0 : (uint64_t)info.st_uid << 32 | info.st_gid;
}

/* ---- What bots may run and never change ---- */

static int bot_writes(const struct stat *info) {
    gid_t gid = info->st_gid;
    int theirs = (gid >= users.first && gid <= users.last) || (users.shared && (gid == users.group || (gid >= FIRST_GROUP && gid <= LAST_GROUP)));
    return dev_users_foreign(info->st_uid) || info->st_uid == NO_USER || (info->st_mode & 0002) || ((info->st_mode & 0020) && theirs);
}

/* Each folder on the way to this resolved path counts. In a sticky one only the
 * owner of an entry can take it away, so that is enough on the way. `whole`
 * asks more of the last one: no bot may add an entry to it either. */
static int safe_way(char *full, int whole) {
    struct stat info;
    for (size_t at = 0, end = strlen(full); at <= end; ++at) {
        if (at < end && (full[at] != '/' || !at)) continue;
        char kept = full[at];
        full[at] = 0;
        int found = !lstat(full, &info);
        full[at] = kept;
        if (!found || (bot_writes(&info) && ((whole && at == end) || !(info.st_mode & S_ISVTX) || !S_ISDIR(info.st_mode) || dev_users_foreign(info.st_uid) || info.st_uid == NO_USER))) return 0;
    }
    return 1;
}

/* 1 when no bot can change or replace what is at this path, nor a link that
 * leads there. */
int32_t dev_users_safe(const char *path, size_t n) {
    char name[PATH_MAX], full[PATH_MAX];
    struct stat info;
    if (!users.on) return 1;
    if (!n || n >= sizeof name || memchr(path, 0, n)) return 0;
    memcpy(name, path, n);
    name[n] = 0;
    if (!realpath(name, full) || !safe_way(full, 1)) return 0;
    for (size_t at = 1, slash = 0; at <= n; ++at) {
        if (at < n && name[at] != '/') continue;
        char kept = name[at];
        name[at] = 0;
        int link = !lstat(name, &info) && S_ISLNK(info.st_mode);
        name[at] = kept;
        if (link) {
            if (dev_users_foreign(info.st_uid) || info.st_uid == NO_USER) return 0;
            kept = name[slash];
            name[slash] = 0;
            int ok = realpath(slash ? name : *path == '/' ? "/" : ".", full) && safe_way(full, 0);
            name[slash] = kept;
            if (!ok) return 0;
        }
        slash = at;
    }
    return 1;
}

static int own_folder(const char *path, size_t n, struct stat *info) {
    char name[PATH_MAX];
    if (!users.on || users.acting != RUNNER || !n || n >= sizeof name || *path != '/' || memchr(path, 0, n)) return -1;
    memcpy(name, path, n);
    name[n] = 0;
    int dir = open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (dir >= 0 && fstat(dir, info)) { close(dir); dir = -1; }
    return dir;
}

/* Lets every bot pass through and read one folder of the runner's. */
int32_t dev_users_open(const char *path, size_t n) {
    struct stat info;
    if (!users.on) return 1;
    int dir = own_folder(path, n, &info);
    int ok = dir >= 0 && !bot_writes(&info) && ((info.st_mode & 0055) == 0055 || (info.st_uid == users.me && !fchmod(dir, 0755)));
    if (dir >= 0) close(dir);
    return ok;
}

/* Gives an empty folder of the runner's to one user, who alone may enter it. */
int32_t dev_users_lend(const char *path, size_t n, uint64_t to) {
    struct stat info;
    int dir = to <= INT32_MAX && dev_users_foreign((uint32_t)to) ? own_folder(path, n, &info) : -1;
    int ok = dir >= 0 && info.st_uid == users.me && !fchmod(dir, 0700) && !fchown(dir, (uid_t)to, group_of((uid_t)to));
    if (dir >= 0) close(dir);
    return ok;
}

/* A folder becomes the runner's before anything in it is looked at, so what
 * was checked cannot be swapped. The first thing that is somebody else's, or
 * no file, folder or link, ends it. */
static int keep_entry(int parent, const char *name, uid_t from, dev_t device, unsigned depth) {
    struct stat info;
    int entry = openat(parent, name, O_PATH | O_NOFOLLOW | O_CLOEXEC);
    int ok = entry >= 0 && !fstat(entry, &info) && info.st_dev == device && depth <= 128;
    /* A second name of a file that was taken already. */
    if (ok && info.st_uid == users.me && S_ISREG(info.st_mode) && info.st_nlink > 1) { close(entry); return 1; }
    ok = ok && info.st_uid == from && (S_ISDIR(info.st_mode) || S_ISREG(info.st_mode) || S_ISLNK(info.st_mode)) &&
        !fchownat(entry, "", users.me, group_of(users.me), AT_EMPTY_PATH);
    if (entry >= 0) close(entry);
    if (!ok || S_ISLNK(info.st_mode)) return ok;
    int folder = S_ISDIR(info.st_mode);
    if (fchmodat(parent, name, folder || (info.st_mode & 0111) ? 0755 : 0644, 0)) return 0;
    if (!folder) return 1;
    int fd = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    DIR *dir = fd < 0 ? NULL : fdopendir(fd);
    if (!dir) { if (fd >= 0) close(fd); return 0; }
    struct dirent *item;
    while (ok && (item = readdir(dir)))
        if (strcmp(item->d_name, ".") && strcmp(item->d_name, "..")) ok = keep_entry(dirfd(dir), item->d_name, from, device, depth + 1);
    closedir(dir);
    return ok;
}

/* Takes a lent folder back with all that its user made there. From then on
 * everyone may read and run it and only the runner may change it. The user
 * must have no process left. */
int32_t dev_users_keep(const char *path, size_t n, uint64_t from) {
    char name[PATH_MAX];
    struct stat info;
    if (!users.on || users.acting != RUNNER || !n || n >= sizeof name || *path != '/' || memchr(path, 0, n) || from > INT32_MAX || !dev_users_foreign((uint32_t)from)) return 0;
    memcpy(name, path, n);
    name[n] = 0;
    return !lstat(name, &info) && S_ISDIR(info.st_mode) && keep_entry(AT_FDCWD, name, (uid_t)from, info.st_dev, 0);
}

/* ---- A group for each checkout ---- */

/* Changes a mode as the one user that may. */
static int mode_as(int fd, uid_t owner, mode_t mode) {
    uid_t before = (uid_t)setfsuid(owner);
    int ok = !fchmod(fd, mode);
    setfsuid(before);
    return ok;
}

/* Where checkouts lie, only the owner of one may rename it or take it away. */
static void seal(int dir) {
    struct stat info;
    if (!fstat(dir, &info) && (info.st_mode & 0020) && !(info.st_mode & S_ISVTX) && (info.st_uid == users.me || info.st_uid == users.shared))
        (void)!mode_as(dir, info.st_uid, (info.st_mode & 07777) | S_ISVTX);
}

static int group_free(gid_t gid) {
    for (size_t i = 0; i < users.gated; ++i) if (users.roots[i].gid == gid) return 0;
    return 1;
}

/* The group of this checkout. One it already has stays, also over a new start
 * of the runner, unless another checkout has it. With `keep` it gets no new one. */
static gid_t root_group(const char *path, gid_t now, int keep) {
    for (size_t i = 0; i < users.gated; ++i) if (!strcmp(users.roots[i].path, path)) return users.roots[i].gid;
    gid_t gid = now >= FIRST_GROUP && now <= LAST_GROUP && group_free(now) ? now : 0;
    if (!gid && keep) return 0;
    if (!gid) {
        if (users.newest < FIRST_GROUP) users.newest = FIRST_GROUP - 1;
        do ++users.newest; while (users.newest <= LAST_GROUP && getgrgid(users.newest));
        if (users.newest > LAST_GROUP) return 0;
        gid = users.newest;
    }
    struct root *roots = realloc(users.roots, (users.gated + 1) * sizeof *roots);
    char *copy = strdup(path);
    if (roots) users.roots = roots;
    if (!roots || !copy) { free(copy); return 0; }
    users.roots[users.gated++] = (struct root){gid, copy};
    if (gid > users.newest) users.newest = gid;
    return gid;
}

/* Gives the checkout at this path below the projects folder a group of its own
 * and shuts everyone else out. No link is followed on the way. 0 for what is
 * no checkout of the bots' user. */
static gid_t gate(const char *path, int keep) {
    char rest[PATH_MAX], *at = rest, *part;
    struct stat info, git;
    size_t n = strlen(users.projects);
    if (strncmp(path, users.projects, n) || path[n] != '/' || strlen(path) >= sizeof rest) return 0;
    snprintf(rest, sizeof rest, "%s", path + n + 1);
    int dir = open(users.projects, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    while (dir >= 0 && (part = strsep(&at, "/"))) {
        int next = -1;
        seal(dir);
        if (*part && strcmp(part, ".") && strcmp(part, "..")) next = openat(dir, part, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        close(dir);
        dir = next;
    }
    if (dir < 0) return 0;
    gid_t gid = 0;
    if (!fstat(dir, &info) && info.st_uid == users.shared && !fstatat(dir, ".git", &git, AT_SYMLINK_NOFOLLOW)) gid = root_group(path, info.st_gid, keep);
    if (gid && ((info.st_gid != gid && fchown(dir, (uid_t)-1, gid)) || ((info.st_mode & 0777) != 0770 && !mode_as(dir, info.st_uid, (info.st_mode & 07000) | 0770)))) gid = 0;
    close(dir);
    return gid;
}

uint32_t dev_users_gate(const char *path, size_t n) {
    char name[PATH_MAX];
    if (users.on != 2 || users.guest || !n || n >= sizeof name || memchr(path, 0, n)) return 0;
    size_t used = 0;
    for (size_t i = 0; i < n; ++i) if (path[i] != '/' || !used || name[used - 1] != '/') name[used++] = path[i];
    while (used > 1 && name[used - 1] == '/') --used;
    name[used] = 0;
    int before = users.acting;
    act_as(RUNNER);
    gid_t gid = gate(name, 0);
    act_as(before);
    return gid;
}

/* Every checkout there is, so that one no turn has worked in yet is shut too. */
static void gate_below(const char *path, int levels, int keep) {
    char name[PATH_MAX];
    int fd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC | (strcmp(path, users.projects) ? O_NOFOLLOW : 0));
    if (fd < 0) return;
    seal(fd);
    DIR *dir = fdopendir(fd);
    if (!dir) { close(fd); return; }
    struct dirent *entry;
    while ((entry = readdir(dir))) {
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
        int size = snprintf(name, sizeof name, "%s/%s", path, entry->d_name);
        if (size < 0 || (size_t)size >= sizeof name) continue;
        if (levels) gate_below(name, levels - 1, keep); else gate(name, keep);
    }
    closedir(dir);
}

static void gate_all(void) {
    char name[PATH_MAX + 16];
    /* First what has a group already, so that no other checkout gets it. */
    for (int keep = 1; keep >= 0; --keep) {
        gate_below(users.projects, 0, keep);
        snprintf(name, sizeof name, "%s/sessions", users.projects);
        gate_below(name, 1, keep);
        snprintf(name, sizeof name, "%s/tasks", users.projects);
        gate_below(name, 1, keep);
    }
    snprintf(name, sizeof name, "%s/repos", users.projects);
    int repos = open(name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (repos >= 0) { seal(repos); close(repos); }
}

/* ---- The start ---- */

/* "USER:GROUP:RANGE" is Tico's image. The runner is then no root, and has
 * what it needs to act for others. A runner that is root may ask for the same. */
static size_t read_shared(const char *text, size_t n) {
    char copy[64];
    unsigned int uid, gid;
    int used = 0;
    if (!memchr(text, ':', n)) return 0;
    struct __user_cap_header_struct header = {_LINUX_CAPABILITY_VERSION_3, 0};
    struct __user_cap_data_struct data[_LINUX_CAPABILITY_U32S_3];
    const uint32_t need = FILES | 1u << CAP_KILL | 1u << CAP_SETGID | 1u << CAP_SETUID;
    if (n >= sizeof copy) return 0;
    memcpy(copy, text, n);
    copy[n] = 0;
    if (sscanf(copy, "%u:%u:%n", &uid, &gid, &used) != 2 || !used || uid < 1000 || !gid || uid > INT32_MAX || gid > INT32_MAX ||
        uid == NO_USER || gid == NO_USER || uid == geteuid() || (geteuid() && (gid < 1000 || gid != getegid())) || syscall(SYS_capget, &header, data) || (data[0].effective & need) != need) return 0;
    users.full = data[0].effective;
    users.shared = uid;
    users.group = gid;
    return (size_t)used;
}

static int read_range(const char *text, size_t n) {
    char copy[32], *end;
    if (!n || n >= sizeof copy || strspn(text, "0123456789-") < n) return 0;
    memcpy(copy, text, n);
    copy[n] = 0;
    char *dash = strchr(copy, '-');
    if (!dash || dash == copy || !dash[1] || strchr(dash + 1, '-')) return 0;
    *dash = 0;
    errno = 0;
    unsigned long long first = strtoull(copy, &end, 10), last = strtoull(dash + 1, NULL, 10);
    if (errno || first < 1000 || last < first || last > INT32_MAX || (first <= 65535 && last >= NO_USER)) return 0;
    users.first = (uid_t)first;
    users.last = (uid_t)last;
    return 1;
}

static int taken(uint64_t number) { return number >= users.first && number <= users.last; }

/* Nobody else on this computer may have one of these numbers, not even in a
 * container that borrows them. */
static int numbers_free(void) {
    char who[160] = "";
    struct passwd *person;
    struct group *group;
    setpwent();
    while (!*who && (person = getpwent()))
        if (taken(person->pw_uid) || taken(person->pw_gid)) snprintf(who, sizeof who, "the user %s", person->pw_name);
    endpwent();
    setgrent();
    while (!*who && (group = getgrent())) if (taken(group->gr_gid)) snprintf(who, sizeof who, "the group %s", group->gr_name);
    endgrent();
    static const char *const lent[] = {"/etc/subuid", "/etc/subgid"};
    for (int i = 0; i < 2 && !*who; ++i) {
        char line[512];
        FILE *file = fopen(lent[i], "re");
        while (file && !*who && fgets(line, sizeof line, file)) {
            unsigned long long first, count;
            char *colon = strchr(line, ':');
            if (!colon || sscanf(colon, ":%llu:%llu", &first, &count) != 2 || !count) continue;
            *colon = 0;
            if (first <= users.last && first + count - 1 >= users.first) snprintf(who, sizeof who, "%.100s in %s", line, lent[i]);
        }
        if (file) fclose(file);
    }
    return *who ? PROBLEM("TICO_RUNNER_BOT_UIDS names numbers that %s has; choose a free range", who) : 1;
}

static int root_folder(int parent, const char *name) {
    struct stat info;
    if (mkdirat(parent, name, 0711) && errno != EEXIST) return -1;
    int fd = openat(parent, name, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) return -1;
    if (!fstat(fd, &info) && info.st_uid == users.me && !fchmod(fd, 0711)) return fd;
    close(fd);
    return -1;
}

/* Everything the runner keeps for itself becomes private, whoever made it. */
static int close_entries(int folder) {
    int copy = openat(folder, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    DIR *dir = copy < 0 ? NULL : fdopendir(copy);
    if (!dir) { if (copy >= 0) close(copy); return 0; }
    int ok = 1;
    struct dirent *entry;
    while (ok && (entry = readdir(dir))) {
        struct stat info;
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..") || !strcmp(entry->d_name, "users")) continue;
        if (fstatat(folder, entry->d_name, &info, AT_SYMLINK_NOFOLLOW)) { ok = errno == ENOENT; continue; }
        if (S_ISLNK(info.st_mode) || !(info.st_mode & 077)) continue;
        ok = !fchmodat(folder, entry->d_name, info.st_mode & 0700, 0) || errno == ENOENT;
    }
    closedir(dir);
    return ok;
}

/* Who owns the folders of earlier runs. */
static int read_owners(int folder, const char *path) {
    int copy = openat(folder, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    DIR *dir = copy < 0 ? NULL : fdopendir(copy);
    if (!dir) { if (copy >= 0) close(copy); return PROBLEM("%s cannot be read", path); }
    int ok = 1;
    struct dirent *entry;
    while (ok && (entry = readdir(dir))) {
        struct stat info;
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
        if (fstatat(folder, entry->d_name, &info, AT_SYMLINK_NOFOLLOW) || !S_ISDIR(info.st_mode) || !plain_name(entry->d_name)) {
            ok = PROBLEM("%s/%s is not a bot's folder", path, entry->d_name);
            continue;
        }
        if (info.st_uid == users.me) continue;
        if ((!taken(info.st_uid) && (!users.shared || info.st_uid != users.shared)) || info.st_gid != group_of(info.st_uid)) {
            ok = PROBLEM("%s/%s belongs to user %u, whom TICO_RUNNER_BOT_UIDS does not name", path, entry->d_name, info.st_uid);
            continue;
        }
        int at = known(entry->d_name);
        if (at < 0) ok = add(entry->d_name, info.st_uid);
        else if (users.list[at].uid != info.st_uid)
            ok = PROBLEM("%s/%s belongs to user %u, and this bot is user %u", path, entry->d_name, info.st_uid, users.list[at].uid);
    }
    closedir(dir);
    /* Folders from before there was a record. */
    for (size_t i = 0; ok && !users.guest && i < users.count; ++i) ok = keep_number(&users.list[i]);
    return ok;
}

static int shared_leftover(const char *name) {
    return !strncmp(name, "bot-", 4) || !strncmp(name, "emp-", 4) || !strcmp(name, "sessions") || !strcmp(name, "tasks") || !strcmp(name, "repos");
}

/* Checkouts from before the image had two users are the runner's. Git refuses
 * one that somebody else has. */
static void take_over(int projects) {
    int copy = dup(projects);
    DIR *dir = copy < 0 ? NULL : fdopendir(copy);
    struct dirent *entry;
    struct stat info;
    if (!dir) { if (copy >= 0) close(copy); return; }
    while ((entry = readdir(dir)))
        if (shared_leftover(entry->d_name) && !fstatat(projects, entry->d_name, &info, AT_SYMLINK_NOFOLLOW) && S_ISDIR(info.st_mode) && info.st_uid == users.me)
            tend(projects, entry->d_name, users.me, users.shared, users.group, info.st_dev, 0);
    closedir(dir);
}

/* Older registrations left files readable to the group. Protect each
 * ordinary file even if the directory is later moved. Never follow links,
 * change another name for the same file, cross mounts or open a device. */
static int close_old_files(int parent, dev_t device, unsigned depth) {
    if (depth > 64) return 0;
    int copy = openat(parent, ".", O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    DIR *dir = copy < 0 ? NULL : fdopendir(copy);
    if (!dir) { if (copy >= 0) close(copy); return 0; }
    int ok = 1;
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(dir);
        if (!entry) { if (errno) ok = 0; break; }
        const char *name = entry->d_name;
        if (!strcmp(name, ".") || !strcmp(name, "..")) continue;
        struct stat pre, seen;
        if (fstatat(parent, name, &pre, AT_SYMLINK_NOFOLLOW)) {
            if (errno != ENOENT) ok = 0;
            continue;
        }
        int folder = S_ISDIR(pre.st_mode);
        if (pre.st_dev != device || (!folder && (!S_ISREG(pre.st_mode) || pre.st_nlink != 1))) continue;
        int fd = openat(parent, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK | (folder ? O_DIRECTORY : 0));
        if (fd < 0) { if (errno != ENOENT) ok = 0; continue; }
        if (fstat(fd, &seen) || pre.st_dev != seen.st_dev || pre.st_ino != seen.st_ino ||
            (!folder && (!S_ISREG(seen.st_mode) || seen.st_nlink != 1))) ok = 0;
        else if (((seen.st_uid != users.me || seen.st_gid != getegid()) && fchown(fd, users.me, getegid())) ||
                 fchmod(fd, folder ? 0700 : 0600)) ok = 0;
        else if (folder && !close_old_files(fd, device, depth + 1)) ok = 0;
        close(fd);
    }
    closedir(dir);
    return ok;
}

/* Keys for every bot lie here, and only the runner may look. In the image a
 * bot can make a folder beside it, so it is there before any bot is. */
static int close_secrets(int projects) {
    struct stat info;
    if (mkdirat(projects, "secrets", 0700) && errno != EEXIST) return 0;
    int dir = openat(projects, "secrets", O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
    if (dir < 0) return 0;
    int ok = !fstat(dir, &info) && info.st_uid == users.me && !fchmod(dir, 0700);
    if (ok && !users.guest) ok = close_old_files(dir, info.st_dev, 0);
    close(dir);
    return ok;
}

static int open_projects(void) {
    struct stat info;
    const char *path = users.projects;
    int fd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (fd < 0) return PROBLEM("the projects folder %s cannot be opened", path);
    if (users.shared) {
        /* The image's own start made this folder the group's. Root's is made so here. */
        if (!users.guest && !users.me && !fstat(fd, &info) && !info.st_uid &&
            (fchown(fd, (uid_t)-1, users.group) || fchmod(fd, (info.st_mode & 0777) | S_ISVTX | 0070))) {
            close(fd);
            return PROBLEM("the projects folder %s cannot be shared with the bots' user", path);
        }
        if (!users.guest && !close_secrets(fd)) {
            close(fd);
            return PROBLEM("%s/secrets is not a folder of the runner's own", path);
        }
        if (!users.guest) take_over(fd);
        close(fd);
        if (!users.guest) gate_all();
        return 1;
    }
    if (fstat(fd, &info) || info.st_uid || (info.st_mode & 022)) {
        close(fd);
        return PROBLEM("the projects folder %s must belong to root, and nobody else may write in it", path);
    }
    int copy = dup(fd);
    DIR *dir = copy < 0 ? NULL : fdopendir(copy);
    char found[NAME_MAX + 1] = "";
    struct dirent *entry;
    while (dir && !*found && (entry = readdir(dir))) if (shared_leftover(entry->d_name)) snprintf(found, sizeof found, "%s", entry->d_name);
    int ok = dir != NULL;
    if (dir) closedir(dir);
    if (*found) ok = PROBLEM("the projects folder %s holds %s from a runner whose bots had no users of their own; name an empty projects_dir", path, found);
    else if (!ok) PROBLEM("the projects folder %s cannot be read", path);
    /* The bots' secrets are the runner's to hand out. */
    if (ok && (fchmod(fd, 0711) || !close_secrets(fd))) ok = PROBLEM("the projects folder %s cannot be made private", path);
    if (ok && (users.homes = root_folder(fd, ".bots")) < 0) ok = PROBLEM("%s/.bots cannot be used", path);
    close(fd);
    return ok;
}

/* The first folder on the way to this path that stops the caller, or the path
 * itself. */
static int blocked(const char *path, int mode, char *out, size_t cap) {
    char part[PATH_MAX];
    if (!*path) return 0;
    snprintf(part, sizeof part, "%s", path);
    for (char *at = part + 1; (at = strchr(at, '/')); ++at) {
        *at = 0;
        if (access(part, X_OK)) { snprintf(out, cap, "%s", part); return 1; }
        *at = '/';
    }
    if (!access(path, mode)) return 0;
    snprintf(out, cap, "%s", path);
    return 1;
}

/* A real child becomes a user of the range and tries what every turn needs. */
static int try_out(const char *program, const char *authority) {
    char where[PATH_MAX + 32], said[PATH_MAX] = "";
    int at = make_user(".check"), pipes[2];
    if (at < 0) return 0;
    uid_t uid = users.list[at].uid;
    snprintf(where, sizeof where, "%s/users/.check", users.root);
    if (pipe2(pipes, O_CLOEXEC)) return PROBLEM("no test process could be started");
    pid_t pid = fork();
    if (!pid) {
        char stop[PATH_MAX] = "";
        struct stat info;
        if (!dev_users_become(uid)) _exit(1);
        if (!blocked(program, X_OK, stop, sizeof stop) && !blocked(where, W_OK | X_OK, stop, sizeof stop) &&
            !blocked(users.projects, X_OK, stop, sizeof stop) && !blocked(authority, R_OK, stop, sizeof stop)) {
            int file = chdir(where) ? -1 : open("try", O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0600);
            int own = file >= 0 && !fstat(file, &info) && info.st_uid == uid && info.st_gid == group_of(uid);
            unlink("try");
            /* What is the runner's alone must stay out of reach. */
            if (!own || !access(users.root, R_OK) || (!users.shared && !access(users.projects, R_OK))) _exit(2);
        }
        _exit(write(pipes[1], stop, strlen(stop)) < 0 ? 1 : *stop ? 3 : 0);
    }
    close(pipes[1]);
    int status = -1;
    ssize_t n = pid < 0 ? 0 : read(pipes[0], said, sizeof said - 1);
    close(pipes[0]);
    if (n > 0) said[n] = 0;
    while (pid > 0 && waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    if (pid > 0 && WIFEXITED(status) && !WEXITSTATUS(status)) return 1;
    if (*said) return PROBLEM("the bots' users cannot reach %s", said);
    return PROBLEM("a test process could not become user %u with its own files", uid);
}

static int copied(char *out, const char *text, size_t n) {
    if (n >= PATH_MAX || memchr(text, 0, n)) return 0;
    memcpy(out, text, n);
    out[n] = 0;
    return 1;
}

/* Inside the state folder. With a program this is the runner's own start, and
 * nothing it needs may be missing. Without one it is a child of that runner,
 * which only has to know the users there are. 1 is ready. */
int32_t dev_users_start(const char *range, size_t rn, const char *projects, size_t pn, const char *program, size_t xn,
                        const char *authority, size_t an) {
    char self[PATH_MAX], ca[PATH_MAX], path[PATH_MAX + 16], *leaf;
    size_t lead = read_shared(range, rn);
    users.me = geteuid();
    if (!lead && memchr(range, ':', rn))
        return PROBLEM("TICO_RUNNER_BOT_UID must be a user from 1000 on, for a runner that is root or is in that user's group with CHOWN, DAC_OVERRIDE, KILL, SETGID and SETUID, as Tico's Docker image starts it");
    if (!read_range(range + lead, rn - lead))
        return PROBLEM("TICO_RUNNER_BOT_UIDS must be a range of free user numbers from 1000 on, such as 20000-20999");
    if (!users.shared && (getuid() || geteuid())) return PROBLEM("TICO_RUNNER_BOT_UIDS needs a runner that is root");
    if (!copied(users.projects, projects, pn) || !copied(self, program, xn) || !copied(ca, authority, an) || *users.projects != '/')
        return PROBLEM("TICO_RUNNER_BOT_UIDS needs an absolute projects_dir");
    for (size_t n = pn; n > 1 && users.projects[n - 1] == '/'; --n) users.projects[n - 1] = 0;
    if (!getcwd(users.root, sizeof users.root) || (users.state = open(".", O_RDONLY | O_DIRECTORY | O_CLOEXEC)) < 0)
        return PROBLEM("the state folder cannot be opened");
    users.guest = !*self;
    if (*self) {
        if (setgroups(0, NULL)) return PROBLEM("the runner may not change its groups");
        /* The kernel drops this lock at the end. Two runners would give one
         * number to two bots. */
        int lock = open("/run/tico-bot-users.lock", O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0600);
        if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB)) return PROBLEM("another runner here gives its bots users of their own (/run/tico-bot-users.lock)");
        if (!numbers_free()) return 0;
        if (!close_entries(users.state) || fchmod(users.state, 0711)) return PROBLEM("the state folder %s cannot be made private", users.root);
        /* The registration's folder may be passed through, and not read. */
        struct stat info;
        snprintf(path, sizeof path, "%s", users.root);
        if ((leaf = strrchr(path, '/')) && leaf != path) *leaf = 0;
        if (!stat(path, &info) && info.st_uid == users.me && !(info.st_mode & 077)) (void)!chmod(path, 0711);
    }
    if ((users.folders = root_folder(users.state, "users")) < 0) return PROBLEM("%s/users cannot be used", users.root);
    if (!open_projects() || !read_book()) return 0;
    snprintf(path, sizeof path, "%s/users", users.root);
    if (!read_owners(users.folders, path)) return 0;
    snprintf(path, sizeof path, "%s/.bots", users.projects);
    if ((!users.shared && !read_owners(users.homes, path)) || (*self && !try_out(self, ca))) return 0;
    users.on = users.shared ? 2 : 1;
    return 1;
}
#else
int32_t dev_users_on(void) { return 0; }
int32_t dev_users_private(void) { return 0; }
uint32_t dev_users_me(void) { return geteuid(); }
uint32_t dev_users_group(void) { return 0; }
int32_t dev_users_hand(const char *path, size_t n, uint64_t from, uint64_t to, uint64_t group) {
    (void)path; (void)n; (void)from; (void)to; (void)group;
    return 0;
}
int32_t dev_users_safe(const char *path, size_t n) { (void)path; (void)n; return 1; }
int32_t dev_users_open(const char *path, size_t n) { (void)path; (void)n; return 1; }
int32_t dev_users_lend(const char *path, size_t n, uint64_t to) { (void)path; (void)n; (void)to; return 0; }
int32_t dev_users_keep(const char *path, size_t n, uint64_t from) { (void)path; (void)n; (void)from; return 0; }
int32_t dev_users_pass(const char *path, size_t n) { (void)path; (void)n; return 1; }
int32_t dev_users_home(const char *path, size_t n, uint64_t uid, uint64_t gid) { (void)path; (void)n; (void)uid; (void)gid; return 1; }
uint64_t dev_users_owner(const char *path, size_t n) { (void)path; (void)n; return 0; }
uint32_t dev_users_acting(void) { return 0; }
int dev_users_foreign(uint32_t owner) { (void)owner; return 0; }
void dev_users_thread(void) {}
int dev_users_become(uint32_t uid) { (void)uid; return 0; }
int32_t dev_users_exec(uint64_t uid, const char *groups, size_t gn, const char *words, size_t n) {
    (void)uid; (void)groups; (void)gn; (void)words; (void)n;
    return 0;
}
void dev_users_enter(const char *list, size_t n) { (void)list; (void)n; }
uint32_t dev_users_gate(const char *path, size_t n) { (void)path; (void)n; return 0; }
uint64_t dev_users_groups(char *out, size_t cap) { if (cap) *out = '0'; return cap ? 1 : 0; }
int32_t dev_act(const char *bot, size_t n) { (void)bot; (void)n; return 0; }
void dev_act_back(int32_t before) { (void)before; }
int32_t dev_act_now(void) { return 0; }
void dev_users_last(void) {}
int32_t dev_users_end(void) { return 0; }
int32_t dev_act_next(uint64_t at) { (void)at; return 0; }
uint32_t dev_users_number(const char *bot, size_t n) { (void)bot; (void)n; return 0; }
uint64_t dev_users_place(int32_t which, char *out, size_t cap) { (void)which; (void)out; (void)cap; return 0; }
uint64_t dev_users_problem(char *out, size_t cap) {
    static const char why[] = "TICO_RUNNER_BOT_UIDS needs Linux";
    if (cap < sizeof why - 1) return 0;
    memcpy(out, why, sizeof why - 1);
    return sizeof why - 1;
}
int32_t dev_users_start(const char *range, size_t rn, const char *projects, size_t pn, const char *program, size_t xn,
                        const char *authority, size_t an) {
    (void)range; (void)rn; (void)projects; (void)pn; (void)program; (void)xn; (void)authority; (void)an;
    return 0;
}
#endif
