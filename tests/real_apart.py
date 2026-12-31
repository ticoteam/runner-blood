"""Another real suite against a root runner that gives each agent a user of its own.

    sudo -E env PATH="$PATH" python3 -B tests/real_apart.py SUITE RUNNER [CASE...]

SUITE is real_os_turns, real_os_service, real_os_git, real_os_disk, real_os_files, real_hub or real_jobs. Its checks
are the ordinary ones. What is different here is what an operator of such a computer would do: the projects folder is
root's, an agent's repository lies in `.bots/AGENT` and is that agent's, and the program is where every user reaches it.
Several computers of real_hub.py run on one machine, so each has its own copy of the lock that keeps two such runners
apart. See docs/bot-users.md."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
SETTING = "TICO_RUNNER_BOT_UIDS"
RANGE = "20000-20999"
LOCK = "/run/tico-bot-users.lock"
# What such a computer does not have: the runner's own Git sign-in is not the agents' (docs/bot-users.md).
NOT_HERE = dict.fromkeys(("bot_new_to_the_computer", "a_turn_with_a_slow_remote", "folder_before_and_after_a_turn"),
                         "it needs the computer's own Git sign-in, which no agent has here")
NOT_HERE.update(
    a_computer_with_a_login_folder_of_its_own="it is about the computer's own sign-ins, which no agent has here",
    computer_key_signs_codex_in="it is about the computer's own sign-ins, which no agent has here",
    operator_key_signs_codex_in="it is about the computer's own sign-ins, which no agent has here",
    an_ai_turned_off_is_not_signed_in_with_a_key="it is about the computer's own sign-ins, which no agent has here",
    accounts_have_names_and_an_ended_login_shows="it is about the computer's own sign-ins, which no agent has here",
    computer_key_signs_claude_in="each agent has a key of its own here, which goes first; real_os_attacks.py checks the computer's",
    company_fallback_for_a_spent_login="an agent whose payer is chosen, as each is here, never falls back, with neither runner",
    named_account_is_removed="it keeps a login from its tool with a folder's mode, which holds nothing back from root",
    an_inbox_summary_on_the_persons_own_plan="the runner writes no inbox summaries here",
    old_session_folders="its folders lie elsewhere here, and real_os_attacks.py checks how one goes",
    fallback_the_hub_can_follow="an agent whose payer is chosen, as each is here, never falls back, with neither runner",
    tico_models_on_a_cloud_machine="Tico's models run on every such computer, which real_os_bots.py checks")
NOT_HERE.update(dict.fromkeys((
    "finished_worktree_saved_and_brought_back", "finished_worktree_that_must_stay", "worktree_follows_its_bot",
    "worktree_of_a_retired_computer", "worktree_prepared_for_a_waiting_task", "commit_with_a_secret_stays_here",
    "commit_nobody_looked_at_stays_here"), "the runner neither saves, moves nor prepares a task's worktree here"))
# An agent's folder has the name of its id. With the short name as the id, as for the agents of a registry and in Tico's
# own tests, a suite knows the folder before the agent exists.
SERVER = """#!{python}
import runpy, sys
sys.path[0] = ""
from backend import hubdb
hubdb.new_bot_id = lambda slug: slug
del sys.argv[1]
runpy.run_module(sys.argv.pop(1), run_name="__main__", alter_sys=True)
"""
# Agents get what pays for their turns from the hub. No key is real, and neither name leads anywhere here.
KEYS = dict(codex=("openai_key", "sk-fixture-openai-key"), claude=("anthropic_key", "sk-ant-fixture-anthropic-key"))
PROVIDERS = ("api.openai.com", "api.anthropic.com")
NUMBERS = {}


def number(slug):
    """The same agent has the same number on every computer, so that a folder both use is its own on both."""
    return NUMBERS.setdefault(slug, 20100 + len(NUMBERS))


def plain(path):
    return Path(str(path))


class Shared(type(Path())):
    """A projects folder whose agents' folders are found where such a runner has them."""

    def __truediv__(self, name):
        first, *rest = str(name).split("/")
        here = plain(self)
        if first.startswith("bot-"):
            seed(self, first[4:])
            return here / ".bots" / first[4:] / str(name)
        if first in ("tasks", "sessions"):
            return next(iter(sorted((here / ".bots").glob(f"*/{name}"))), here / str(name))
        return here / str(name)

    def iterdir(self):
        yield from (path for path in plain(self).iterdir() if path.name != ".bots")
        yield from (plain(self) / ".bots").glob("*/*")

    def glob(self, pattern):
        yield from plain(self).glob(pattern)
        yield from (plain(self) / ".bots").glob(f"*/{pattern}")


def seed(projects, slug):
    """An agent's place, before the runner knows the agent. A runner takes over who owns it when it starts."""
    places = plain(projects) / ".bots"
    if not places.exists():
        places.mkdir()
        places.chmod(0o711)
    if not (places / slug).exists():
        (places / slug).mkdir(mode=0o700)
        os.chown(places / slug, number(slug), number(slug))


def give(folder, owner):
    """What root made in it is its owner's."""
    for place, _, names in os.walk(folder):
        for path in (place, *(os.path.join(place, name) for name in names)):
            try:
                if os.lstat(path).st_uid == 0:
                    os.lchown(path, owner, owner)
            except FileNotFoundError:
                pass


def settle(projects):
    for place in (plain(projects) / ".bots").glob("*"):
        give(place, place.stat().st_uid)


def commands(rewrite):
    """Root's Git may look at an agent's repository, and what a suite asks of the system goes through `rewrite`."""
    # A file, because Git hands the words of its environment to no Git at the other end of a push.
    settings = Path(tempfile.mkdtemp(prefix="apart-git-", dir="/tmp")) / "config"
    settings.write_text("[safe]\n\tdirectory = *\n")
    settings.parent.chmod(0o755)
    os.environ["GIT_CONFIG_GLOBAL"] = str(settings)
    ordinary = subprocess.run

    def run(words, *more, **options):
        words = rewrite(words) if isinstance(words, list) else words
        if options.get("env") and Path(str(words[0])).name == "git":
            options["env"] = {**options["env"], "GIT_CONFIG_GLOBAL": str(settings)}
        return ordinary(words, *more, **options)

    subprocess.run = run


def real_os(suite):
    """The suites of tests/real_os.py. The runner is a service of the system here, and not of a person."""
    import real_os

    # `service install` writes where a person's services are.
    services = Path.home() / ".config/systemd/user"
    if suite == "real_os_service" and not services.is_symlink():
        services.parent.mkdir(parents=True, exist_ok=True)
        assert not services.exists(), f"{services} is somebody else's"
        services.symlink_to("/etc/systemd/system")

    def rewrite(words):
        if str(words[0]) == "/bin/bash":
            return [str(word).replace("systemctl --user", "systemctl") for word in words]
        return [word for word in words if word != "--user"] if Path(str(words[0])).name == "systemctl" else words

    commands(rewrite)
    ordinary = real_os.call

    def call(*words, **options):
        done = ordinary(*words, **options)
        if "install" in words and "service" in words:
            unit = services / "tico-bot.service"
            unit.write_text(unit.read_text().replace("[Service]\n", f'[Service]\nEnvironment="{SETTING}={RANGE}"\n'))
        return done

    real_os.call = call

    class Bench(real_os.Bench):
        def __init__(self, runner, root, tico=None, registration=None, work=None):
            work = work or root / "work"
            work.mkdir(parents=True)
            super().__init__(runner, root, tico, registration, Shared(work))
            shutil.copy(self.runner, root / "bin/runner")
            self.runner = root / "bin/runner"
            for folder in {work.parent, self.config.parent.parent}:
                folder.chmod(folder.stat().st_mode & 0o777 | 0o711)
            (root / "progress").touch()
            (root / "progress").chmod(0o666)

        def environment(self, **extra):
            return super().environment(**{SETTING: RANGE, **extra})

        def script(self, name, text):
            # An agent has only its home and its repository to write in.
            super().script(name, text.replace("@/work", "$HOME"))
            journal = self.root / "journal" / name
            if not journal.exists():
                journal.touch()
                journal.chmod(0o666)

        def open_up(self):
            for name in ("journal", "pids", "up"):
                if (self.root / name).exists():
                    (self.root / name).chmod(0o777)
            settle(self.work)

        def start(self, prefix=(), **extra):
            self.open_up()
            super().start([word for word in prefix if word != "--user"], **extra)

        def send(self, *words, **options):
            # A service starts without `start`.
            self.open_up()
            return super().send(*words, **options)

    real_os.Bench = Bench
    script = HERE / f"{suite}.py"
    text = script.read_text()
    if suite == "real_os_turns":
        # That one is about the other way to have a user, which the image uses.
        assert text.count(", bot_user]") == 1
        text = text.replace(", bot_user]", "]")
    if suite == "real_os_disk":
        # Its folders are those of bots that share one user. Two cases of real_os_attacks.py look at the others.
        assert text.count("[room, installs, worktrees]") == 1
        text = text.replace("[room, installs, worktrees]", "[installs, worktrees]")
    # In place, so that a suite which starts itself again comes back to this program.
    exec(compile(text, str(script), "exec"), {"__name__": "__main__", "__file__": str(script)})


def hub(suite, runner):
    """The suites against Tico's own server."""
    import real_hub
    if suite == "real_jobs":
        import real_jobs  # noqa: F401  It puts its own cases in the place of the others.

    commands(lambda words: words)
    at_home = 'pathlib.Path(os.environ["HOME"])'
    assert real_hub.STOCK.count(at_home) == 1
    real_hub.STOCK = real_hub.STOCK.replace(at_home, 'pathlib.Path.cwd().parents[3] / "home"')
    sources = (HERE / "real_hub.py").read_text() + (HERE / "real_jobs.py").read_text()
    slugs = set(re.findall(r'(?:\.bot\(|slug=|folder\(|ready\(|Stock\(company, )"([a-z0-9-]+)"|"bot-([a-z0-9-]+)"', sources))
    slugs = {one or other for one, other in slugs} | {"assistant"}
    for line in sources.splitlines():
        if "company.computer(name)" in line:
            slugs |= {name + part for name in re.findall(r'"([a-z-]+)"', line) for part in ("closes", "moves")}
    for slug in sorted(slugs):
        number(slug)
    place = Path(tempfile.mkdtemp(prefix="acme-runner-", dir="/tmp"))
    place.chmod(0o755)
    shutil.copy(runner, place / "tico-runner")
    computers = []

    class Computer(real_hub.Computer):
        def __init__(self, hub, root, runner, label):
            super().__init__(hub, root, place / "tico-runner", label)
            self.projects, self.last = Shared(self.projects), ""
            self.env[SETTING] = RANGE
            lock, start = self.root / "lock", self.root / "start"
            lock.touch(mode=0o600)
            start.write_text("#!/bin/sh\nexec unshare --mount --propagation slave /bin/sh -c "
                             f"'mount --bind \"$0\" {LOCK}; exec \"$@\"' {lock} {self.runner} \"$@\"\n")
            start.chmod(0o755)
            self.runner = start
            self.root.chmod(0o777)
            (self.root / "journal").touch()
            (self.root / "journal").chmod(0o666)
            # A watcher has its agent's home, so it finds the one of the test by its place.
            (self.home / "stock.log").touch()
            (self.home / "stock.log").chmod(0o666)
            (self.home / ".config").mkdir()
            self.seeds()
            computers.append(self)

        def seeds(self):
            for slug in NUMBERS:
                seed(self.projects, slug)

        def folder(self, slug):
            self.last = slug
            return super().folder(slug)

        def start(self, browser=False):
            self.seeds()
            tidy()
            return super().start(browser)

    def tidy():
        """Every repository, also one that stands for GitHub, belongs to the agent that uses it."""
        for computer in computers:
            if not computer.root.exists():
                continue
            settle(computer.projects)
            for path in (*computer.root.glob("*"), *computer.root.parent.glob("*.git")):
                if (path / ".git").is_dir() or (path / "HEAD").is_file():
                    slug = re.sub(r"\.git$|-clean$|-drafted$", "", path.name)
                    slug = slug if slug in NUMBERS else computer.last
                    if slug:
                        give(path, number(slug))

    class Company(real_hub.Company):
        def __init__(self, root, *more):
            Path(root).chmod(0o755)
            super().__init__(root, *more)
            found = self.hub.rows("SELECT id FROM bots WHERE slug='assistant'")
            assert found == [dict(id="assistant")], found
            pays(self.hub, "assistant")

        def explain(self, mark):
            super().explain(mark)
            print("--- hub: what it knows of the computers")
            for row in self.hub.rows("SELECT readiness FROM runner_states"):
                print("   ", str(row["readiness"])[:3000])

        def close_computers(self):
            super().close_computers()
            computers.clear()

    class Hub(real_hub.Hub):
        def start(self):
            server = self.root / "server.py"
            server.write_text(SERVER.format(python=self.python))
            server.chmod(0o755)
            python, self.python = self.python, str(server)
            super().start()
            self.python = python

    ordinary = real_hub.Hub.call

    def pays(hub, slug):
        # Each agent has its own, because one that is used up keeps every agent on it waiting.
        picks = {}
        for runtime, (kind, secret) in KEYS.items():
            key = ordinary(hub, "POST", "model-subscriptions",
                           dict(kind=kind, name=f"{runtime} {slug}", secret=f"{secret}-{slug}", owner_id=""))
            picks[runtime] = dict(kind="key", subscription_id=key["id"])
        ordinary(hub, "PUT", f"bots/{slug}/subscriptions", dict(subscriptions=picks))

    def call(self, method, path, body=None):
        if method != "GET":
            tidy()
        answer = ordinary(self, method, path, body)
        if (method, path) == ("POST", "bots"):
            pays(self, body["slug"])
        return answer

    Hub.call = call
    real_hub.Hub, real_hub.Computer, real_hub.Company = Hub, Computer, Company
    with open("/etc/hosts", "a") as hosts:
        hosts.write("".join(f"127.0.0.1 {name}\n" for name in PROVIDERS))
    Path(LOCK).touch(mode=0o600)
    os.environ["RUNNER_TEMP"] = "/tmp"
    for case in list(real_hub.CASES):
        if case.__name__ in NOT_HERE:
            real_hub.CASES.remove(case)
            print("not asked:", case.__name__ + ",", NOT_HERE[case.__name__], flush=True)
    real_hub.main()


if __name__ == "__main__":
    assert os.geteuid() == 0, "this needs a runner that is root"
    suite = Path(sys.argv[0]).stem
    if suite == "real_apart":
        # The name of this program says which suite it is, also when the suite starts it again.
        suite, *words = sys.argv[1:]
        link = Path(tempfile.mkdtemp(prefix="apart-", dir="/tmp")) / f"{suite}.py"
        link.symlink_to(Path(__file__).resolve())
        os.execv(sys.executable, [sys.executable, "-B", str(link), *words])
    sys.path.insert(0, str(HERE))
    # The agents have to reach Tico's source and its Python, which are below this folder.
    home = Path("/home/runner")
    if home.exists():
        home.chmod(home.stat().st_mode & 0o777 | 0o001)
    if suite in ("real_hub", "real_jobs"):
        hub(suite, sys.argv[1])
    else:
        real_os(suite)
