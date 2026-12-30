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
    os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="safe.directory", GIT_CONFIG_VALUE_0="*")
    ordinary = subprocess.run

    def run(words, *more, **options):
        words = rewrite(words) if isinstance(words, list) else words
        if options.get("env") and Path(str(words[0])).name == "git":
            options["env"] = {**options["env"], **{key: value for key, value in os.environ.items() if key.startswith("GIT_CONFIG_")}}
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
    # In place, so that a suite which starts itself again comes back to this program.
    exec(compile(text, str(script), "exec"), {"__name__": "__main__", "__file__": str(script)})


def hub(suite, runner):
    """The suites against Tico's own server."""
    import real_hub
    if suite == "real_jobs":
        import real_jobs  # noqa: F401  It puts its own cases in the place of the others.

    commands(lambda words: words)
    sources = (HERE / "real_hub.py").read_text() + (HERE / "real_jobs.py").read_text()
    slugs = set(re.findall(r'(?:\.bot\(|slug=|folder\(|ready\()"([a-z0-9-]+)"|"bot-([a-z0-9-]+)"', sources))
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
            (self.home / ".config").mkdir()
            self.seeds()
            computers.append(self)

        def seeds(self):
            for slug in NUMBERS:
                seed(self.projects, slug)

        def folder(self, slug):
            self.last = slug
            return super().folder(slug)

        def start(self):
            self.seeds()
            tidy()
            return super().start()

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

        def close_computers(self):
            super().close_computers()
            computers.clear()

    ordinary = real_hub.Hub.call

    def call(self, method, path, body=None):
        if method != "GET":
            tidy()
        return ordinary(self, method, path, body)

    real_hub.Hub.call, real_hub.Computer, real_hub.Company = call, Computer, Company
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
