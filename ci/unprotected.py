"""Takes out of this checkout what tests/real_os_attacks.py and tests/real_image.py attack with --unprotected.

It changes the source of a throwaway build and nothing else. A text that is not
there exactly as often as expected ends it, so it cannot fall behind the source."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CUTS = [
    # The book of numbers that were given out before.
    ("src/isolation/users.c", "static int read_book(void) {\n", "static int read_book(void) {\n    if (users.state >= 0) return 1;\n", 1),
    ("src/isolation/users.c", "    if (user->kept) return 1;\n", "    if (user->uid) return 1;\n", 1),
    # The user of the shared browser.
    ("src/browser_bridge.blood", "Local.act(BROWSER_USER)", "Local.act(BROWSER_USER[0..0])", 3),
    # Only plain files are read, and never waited for.
    ("src/host.c", "    int fd = open(name, O_RDONLY | O_CLOEXEC | O_NONBLOCK);\n    if (fd < 0) return -1;\n    size_t used = 0;\n    int64_t size = -1;\n",
     "    int fd = open(name, O_RDONLY | O_CLOEXEC);\n    if (fd < 0) return -1;\n    size_t used = 0;\n    int64_t size = -1;\n", 1),
    # The most places at the Git desk for a user that asks nothing, and for an agent that asks.
    ("src/isolation/probe.c", "same > DESK_GUEST", "same > DESK_SEATS", 1),
    ("src/credential_desk.blood", "waiting >= DESK_ASKS", "waiting > 1000000", 1),
    # In Tico's image, Pi's user of its own and the group of each checkout.
    ("src/bot_users.blood", 'usage_runtime(harness) == "pi" || gateway_turn(t)', 'harness.is_empty() || gateway_turn(t)', 1),
    ("src/isolation/users.c", "static gid_t root_group(const char *path, gid_t now, int keep) {\n",
     "static gid_t root_group(const char *path, gid_t now, int keep) {\n    if (users.shared) return FIRST_GROUP;\n", 1),
    # The home of an agent's own, without the computer's sign-ins.
    ("src/bot_users.blood", 'vars.insert("HOME", empty_or(users_told(0), "/nonexistent"))', 'vars.insert("HOME", host_env("HOME"))', 1),
    # The folder with the model keys, the turns that get one, and where the runner looks for it.
    ("src/isolation/users.c", "!fchmod(dir, 0700);\n    close(dir);\n    return ok;\n}\n\nstatic int open_projects",
     "!fchmod(dir, 0777);\n    close(dir);\n    return ok;\n}\n\nstatic int open_projects", 1),
    ("src/accounts/claude_key.blood", 'if usage_runtime(t.real.harness) != "claude" || flag(', "if flag(", 1),
    ("src/accounts/claude_key.blood", "claude_key(shared_projects(projects))", "claude_key(if is_present(\"$projects/secrets\") { projects.clone() } else { shared_projects(projects) })", 1),
    # In the image: whose a login is that a person starts in Tico.
    ("src/bot_users.blood", "    let was = Local.act(CHECK_USER)\n    if there", '    let was = Local.act("")\n    if there', 1),
    # In the image: whose the logins of a profile are.
    ("src/profile_command.blood", "Local.users_home(place, user, group) != 1", "user + group == 0", 1),
    # Whom the runner publishes an agent's old commits as, and clones a folder again as.
    ("src/turn_place.blood", "!string(ask, \"copy\").is_empty() { -1 } else { Local.act(bot) }",
     "!string(ask, \"copy\").is_empty() { -1 } else { Local.act(if string(ask, \"what\") == \"publish\" || string(ask, \"what\") == \"heal\" { \"\" } else { bot.clone() }) }", 1),
    # In the image: whose a clone made ahead of time is, and whether a program of another user may work in a folder.
    ("src/repository_desk.blood", "Local.act(CHECK_USER)\n            bring_base", "Local.act(\"\")\n            bring_base", 1),
    ("src/repository_desk.blood", "if Local.users_on() == 2 { own_turn_users() }", "if Local.users_on() == 9 { own_turn_users() }", 1),
    ("src/spare_tree.blood", "folders_in_use(other, other)", "folders_in_use(0, 0)", 1),
    # A task's worktree that goes between turns: whose rights that has, and in the image whether a program works in it.
    # Not both in the image: there Git looks at no worktree for the runner itself, and it would stay for that reason.
    ("src/session_sweep.blood", "if kind == 1 { bot.clone() }", 'if kind == 1 { "" }', 1),
    ("src/session_sweep.blood", 'if Local.users_on() == 2 { ask.push("other_user"', 'if Local.users_on() == 9 { ask.push("other_user"', 1),
    # Whose rights the runner reads an agent's bot.yaml with, and takes back what its watcher wrote.
    ("src/watch_desk.blood", "Local.act(bot)", 'Local.act("")', 3),
    ("src/watch_run.blood", "    let was = Local.act(bot)\n    state_back(", '    let was = Local.act("")\n    state_back(', 1),
    # Whose rights the runner reads for Health with what an agent declares.
    ("src/bot_words.blood", "Local.act(user)", 'Local.act("")', 2),
    # Whose rights the clean-up has, and that it asks Git about no folder with a pipe in it.
    ("src/disk_sweep.blood", "Local.act(users[i].name)", 'Local.act("")', 1),
    ("src/disk_sweep.blood", "Local.users_on() != 0 && look_over(folder)", "Local.users_on() == 9 && look_over(folder)", 1),
    # Who runs npm and the install scripts of the AI commands, and the browser that Health tries.
    ("src/commands/harness_work.blood", "Local.act(TOOLS_USER)\n    let said = copy_command(", 'Local.act("")\n    let said = copy_command(', 1),
    ("src/isolation/users.c", "        if (link) {\n", "        if (link && !users.on) {\n", 1),
    ("src/claude_offers.blood", "Local.act(CHECK_USER)\n    offers_ask", 'Local.act("")\n    offers_ask', 1),
    ("src/health_probes.blood", "Local.act(CHECK_USER)", 'Local.act("")', 1),
    # What the hub hears of the runner's last errors.
    ("src/scheduler.blood", "trouble.apart = Local.users_on() != 0", "trouble.apart = false", 1),
    # The look through /tmp and the job user's folder, after a job and before the next.
    ("src/jobs/keeper.blood", 'KEEP_TIDY: str = r#"me=$(id -u);', 'KEEP_TIDY: str = r#"exit 0; me=$(id -u);', 1),
    ("src/jobs/keeper.blood", 'KEEP_ALONE: str = r#"chmod', 'KEEP_ALONE: str = r#"exit 0; chmod', 1),
    ("src/jobs/keeper.blood", "!k.user.is_empty() && !keep_emptied(mut k)", "!k.user.is_empty() && k.id.is_empty()", 1),
]

for name, old, new, times in CUTS:
    path = ROOT / name
    text = path.read_text()
    if text.count(old) != times:
        raise SystemExit(f"{name} holds this {text.count(old)} times and not {times}: {old!r}")
    path.write_text(text.replace(old, new))
print(f"{len(CUTS)} protections are gone from this checkout")
