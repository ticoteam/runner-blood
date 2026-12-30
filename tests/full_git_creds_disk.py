"""Credentials, gh, remotes, adoption and disk cleanup in disposable fixtures.

Every remote is a local bare repository, gh and docker are fake programs, and
every token is made up. Nothing reads the network, the real home folder, the
real Docker daemon or a real repository.
"""

import fcntl
import hashlib
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import time

RUNNER = Path(sys.argv[1]).resolve()
NAME = "fixture/project"
GB = 1 << 30
DAY = 86400
ENV = {
    "PATH": os.defpath, "HOME": "/dev/null", "LC_ALL": "C",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "Fixture", "GIT_COMMITTER_NAME": "Fixture",
    "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
}
MISSING = "Tico runner: no GitHub App token for this repository"


def git(path, *args, check=True, **options):
    return subprocess.run(["/usr/bin/git", *args], cwd=path, env=ENV, capture_output=True, text=True,
                          timeout=20, check=check, **options).stdout.strip()


def configure(root, **extra):
    path = root / "runner.json"
    path.write_text(json.dumps(dict(url="http://127.0.0.1:9999", token="synthetic", runner_id="r1", **extra)))
    path.chmod(0o600)


def private(root, name, value):
    path = root / name
    path.write_text(json.dumps(value))
    path.chmod(0o600)


def run(root, *args, stdin="", env=None, timeout=30):
    return subprocess.run([RUNNER, *args], cwd=root, env=dict(ENV, **(env or {})), input=stdin,
                          capture_output=True, text=True, timeout=timeout)


def worktree(root, action, task="task-1", refused=False):
    result = run(root, "worktree", action, NAME, task)
    row = json.loads(result.stdout)
    assert ("error" in row) == refused and result.returncode == int(refused), (action, row)
    return row["error"]["detail"] if refused else row


class Service:
    """The runner's own credential socket, for a bounded number of requests."""

    def __init__(self, root, requests, grants):
        self.path = root / "cred.sock"
        private(root, ".credential-service.json", dict(requests=requests, timeout_ms=15000, grants=grants))
        self.process = subprocess.Popen([RUNNER, "worktree", "credential-serve", NAME], cwd=root, env=ENV,
                                        stdout=subprocess.PIPE, text=True)

    def __enter__(self):
        deadline = time.monotonic() + 10
        while not self.path.exists():
            assert self.process.poll() is None and time.monotonic() < deadline, "no credential socket"
            time.sleep(0.02)
        return self

    def ask(self, line):
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(10)
            # The name appears a moment before the service listens on it.
            for _ in range(100):
                try:
                    client.connect(str(self.path))
                    break
                except ConnectionRefusedError:
                    time.sleep(0.02)
            client.sendall(line.encode() + b"\n")
            return json.loads(client.makefile().readline())

    def __exit__(self, kind, *_):
        if kind:
            self.process.kill()
        body = self.process.communicate(timeout=20)[0]
        if not kind:
            self.served = json.loads(body)["served"]
            assert not self.path.exists()


def grants():
    return [dict(attempt="bearer-one", token="t-general", tokens=[dict(token="t-project", repositories=["Fixture/Project"])]),
            dict(attempt="bearer-two", token="", history="Bot history is off"),
            dict(attempt="bearer-old", token="t-old", expires_at=1)]


def credentials(root):
    request = "protocol=https\nhost=github.com\npath=fixture/project.git\n\n"
    arguments = ("git-credential", "--socket", "cred.sock", "--bot", "b1", "get")
    configure(root)
    # The synthetic reply stays the default, whatever the environment says.
    assert run(root, *arguments, stdin=request, env={"GH_TOKEN": "t-env"}).stdout == "quit=true\n"
    assert run(root, "gh", "pr", "list").returncode == 2

    configure(root, git_credentials="socket")
    one = {"HUB_TOKEN": "bearer-one"}
    with Service(root, 10, grants()) as service:
        assert stat.S_IMODE(service.path.lstat().st_mode) == 0o600
        assert service.ask('{"token":"bearer-one","repository":"fixture/project"}') == {"token": "t-project"}
        assert service.ask("[1]") == {"error": "bad request"}
        assert service.ask('{"token":"nobody"}') == {"error": "unknown attempt"}
        assert service.ask('{"token":"bearer-one","purpose":"mail"}') == {"error": "bad purpose"}
        assert "expired" in service.ask('{"token":"bearer-old"}')["error"]
        found = run(root, *arguments, stdin=request, env=one)
        assert found.stdout == "username=x-access-token\npassword=t-project\n" and not found.stderr
        other = run(root, *arguments, stdin=request.replace("project", "other"), env=one)
        assert other.stdout == "quit=true\n" and other.stderr.startswith(MISSING + ": fixture/other is not in")
        # The token a turn started with does not overrule that, because it says nothing of its repositories.
        kept = run(root, *arguments, stdin=request.replace("project", "other"), env=dict(one, GH_TOKEN="t-start"))
        assert kept.stdout == "quit=true\n" and kept.stderr == other.stderr
        withheld = run(root, *arguments, stdin=request, env={"HUB_TOKEN": "bearer-two"})
        assert withheld.stdout == "quit=true\n" and "Bot history is off" in withheld.stderr
        # Git itself speaks the protocol through the same kind of helper line.
        helper = f"!f() {{ [ \"$1\" = get ] || exit 0; exec '{RUNNER}' git-credential --socket cred.sock --bot b1; }}; f"
        filled = subprocess.run(
            ["/usr/bin/git", "-c", f"credential.helper={helper}", "-c", "credential.useHttpPath=true", "credential", "fill"],
            cwd=root, env=dict(ENV, **one), input=request, capture_output=True, text=True, timeout=20)
        assert "password=t-project" in filled.stdout, filled.returncode
    assert service.served == 10

    # A company without the GitHub App leaves this computer its own sign-in.
    home = root / "home"
    home.mkdir()
    (home / ".gitconfig").write_text("[credential]\n\thelper = \"!f() { echo username=person; echo password=own-token; }; f\"\n")
    bare = dict(HUB_TOKEN="bearer-none", HOME=str(home))
    program = root / "own-gh"
    program.write_text('#!/bin/sh\nprintf "%s|%s" "${GH_TOKEN-none}" "$*"\n')
    program.chmod(0o700)
    with Service(root, 3, [dict(attempt="bearer-none", configured=False), dict(attempt="bearer-two", token="")]) as service:
        own = run(root, *arguments, stdin=request, env=bare)
        assert "username=person\n" in own.stdout and "password=own-token\n" in own.stdout, (own.stdout, own.stderr)
        listed = run(root, "gh", "pr", "list", "-R", "fixture/project",
                     env=dict(bare, TICO_CRED_SOCKET="cred.sock", TICO_GITHUB_GH=str(program)))
        assert listed.stdout == "none|pr list -R fixture/project", (listed.stdout, listed.stderr)
        # With the App, a repository without a token never falls back to it.
        refused = run(root, *arguments, stdin=request, env=dict(bare, HUB_TOKEN="bearer-two"))
        assert refused.stdout == "quit=true\n"

    # Other hosts and protocols get silence. Store and erase do nothing.
    for changed in (request.replace("github.com", "example.invalid"), request.replace("https", "http")):
        silent = run(root, *arguments, stdin=changed, env=one)
        assert (silent.returncode, silent.stdout, silent.stderr) == (0, "", "")
    for verb in ("store", "erase"):
        assert run(root, *arguments[:-1], verb, stdin=request, env=one).stdout == ""
    gone = run(root, *arguments, stdin=request, env=one)
    assert gone.stdout == "quit=true\n" and "did not answer" in gone.stderr
    # Without the runner it is all there is.
    start = run(root, *arguments, stdin=request, env=dict(one, GH_TOKEN="t-start"))
    assert start.stdout.endswith("password=t-start\n")
    # A held token needs ten minutes. The start-of-turn one is the last resort.
    rows = [dict(token="t-held", repositories=["fixture/project"], expires_at="2999-01-01T00:00:00Z")]
    held = run(root, *arguments, stdin=request, env={"TICO_GITHUB_TOKENS": json.dumps(rows)})
    assert held.stdout.endswith("password=t-held\n")
    # A token that would add a protocol line is no token.
    assert run(root, *arguments, stdin=request, env={"GH_TOKEN": "a\nhost=evil"}).stdout == "quit=true\n"


def crowd(root):
    """A helper that finds the service's queue full waits for its turn."""
    if sys.platform != "linux":
        return  # Elsewhere a full queue refuses the connection, like no service at all.
    configure(root, git_credentials="socket")
    waiting = []
    with socket.socket(socket.AF_UNIX) as service:
        service.bind(str(root / "cred.sock"))
        service.listen(0)
        service.settimeout(10)
        while True:
            client = socket.socket(socket.AF_UNIX)
            client.setblocking(False)
            waiting.append(client)
            try:
                client.connect(str(root / "cred.sock"))
            except BlockingIOError:
                break
        helper = subprocess.Popen([RUNNER, "git-credential", "--socket", "cred.sock", "--bot", "b1", "get"], cwd=root,
                                  env=dict(ENV, HUB_TOKEN="bearer"), stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            helper.stdin.write("protocol=https\nhost=github.com\npath=fixture/project.git\n\n")
            helper.stdin.close()
            time.sleep(1)
            for _ in waiting[:-1]:
                service.accept()[0].close()
            with service.accept()[0] as link:
                link.settimeout(10)
                assert json.loads(link.makefile().readline())["token"] == "bearer"
                link.sendall(b'{"token":"t-late"}\n')
            assert helper.stdout.read() == "username=x-access-token\npassword=t-late\n" and helper.wait(10) == 0
        finally:
            helper.kill()
            helper.wait()
            for client in waiting:
                client.close()


def shim(root):
    program = root / "fake-gh"
    program.write_text('#!/bin/sh\nprintf "%s|%s|%s|%s" "$GH_TOKEN" "$GITHUB_TOKEN" "${TICO_GITHUB_TOKENS-none}" "${HUB_TOKEN-none}"\n'
                       'for a in "$@"; do printf "|%s" "$a"; done\nexit 7\n')
    program.chmod(0o700)
    configure(root, git_credentials="socket")
    rows = [dict(token="t-web", repositories=["acme/web"], expires_at="2999-01-01T00:00:00Z")]
    env = {"TICO_GITHUB_GH": str(program), "TICO_GITHUB_TOKENS": json.dumps(rows), "HUB_TOKEN": "bearer"}
    result = run(root, "gh", "pr", "create", "--title", "acme/x y", "-R", "Acme/Web", env=env)
    assert result.returncode == 7
    assert result.stdout == "t-web|t-web|none|none|pr|create|--title|acme/x y|-R|Acme/Web"
    denied = run(root, "gh", "pr", "list", "--repo=acme/other", env=env)
    assert denied.returncode == 1 and denied.stderr.startswith(MISSING) and not denied.stdout
    absent = run(root, "gh", "pr", "list", "-R", "acme/web", env=dict(env, TICO_GITHUB_GH=""))
    assert absent.returncode == 1 and "gh is not installed" in absent.stderr
    itself = run(root, "gh", "pr", "list", "-R", "acme/web", env=dict(env, TICO_GITHUB_GH=str(RUNNER)))
    assert itself.returncode == 127 and "could not run gh" in itself.stderr


def remotes(root):
    configure(root)
    worktree(root, "sync")
    worktree(root, "add")
    base = root / "repos/fixture__project"
    lane = root / "tasks/task-1/fixture__project"
    bare = root / "remotes/project.git"
    bare.mkdir(parents=True)
    git(bare, "init", "--bare", "--quiet", "--template=", "--initial-branch=main")
    git(base, "push", "--quiet", str(bare), "main:refs/heads/main")
    settings = (base / ".git/config").read_bytes()

    def request(**extra):
        private(root, ".remote-request.json", dict(dict(remote="remotes/project.git"), **extra))

    request(branch="main")
    first = worktree(root, "fetch-remote")
    assert first["head"] == git(bare, "rev-parse", "main") and not first["rewritten"]
    assert worktree(root, "fetch-remote")["state"] == "current"

    request()
    (lane / "new.txt").write_text("task work\n")
    git(lane, "add", "new.txt")
    git(lane, "commit", "--quiet", "-m", "Task work")
    pushed = worktree(root, "push-remote")
    branch, head = pushed["branch"], git(lane, "rev-parse", "HEAD")
    assert pushed["state"] == "pushed" and git(bare, "rev-parse", f"refs/heads/{branch}") == head
    assert worktree(root, "push-remote")["state"] == "current"

    # A commit that a killed turn left unchecked goes nowhere, and neither does one that is known to hold a secret.
    (lane / "key.txt").write_text("fixture-4c81e09d7b\n")
    git(lane, "add", "key.txt")
    git(lane, "commit", "--quiet", "-m", "A key")
    digest = lambda text: hashlib.sha256(text.encode()).hexdigest()
    left = base / ".git" / f"tico-unchecked-{digest(str(lane.resolve()))[:16]}-run-1"
    left.write_text(json.dumps(dict(run="run-1", since=head, granted=[])))
    assert "not checked for secrets yet" in worktree(root, "push-remote", refused=True)
    left.unlink()
    change = git(lane, "log", "-1", "-p", "--cc", "-U0", "--format=commit %H").splitlines()
    held = base / ".git/tico-held-commits"
    held.write_text(digest("".join(line + "\n" for line in change if not line.startswith(("commit ", "@@", "index ")))) + "\n")
    assert "contains a secret" in worktree(root, "push-remote", refused=True)
    assert git(bare, "rev-parse", f"refs/heads/{branch}") == head
    assert not git(bare, "log", "--all", "--format=%H", "-Sfixture-4c81e09d7b")
    held.unlink()
    git(lane, "reset", "--quiet", "--hard", head)

    # Someone else's commit on the remote branch is never overwritten.
    peer = root / "peer"
    git(root, "clone", "--quiet", "--branch", branch, str(bare), "peer")
    git(peer, "commit", "--quiet", "--allow-empty", "-m", "Peer work")
    git(peer, "push", "--quiet", "origin", branch)
    theirs = git(peer, "rev-parse", "HEAD")
    git(lane, "commit", "--quiet", "--allow-empty", "-m", "More task work")
    assert "commits this checkout does not" in worktree(root, "push-remote", refused=True)
    assert git(bare, "rev-parse", f"refs/heads/{branch}") == theirs
    assert (base / ".git/config").read_bytes() == settings

    # No address outside the fixture, and no network without real credentials.
    for remote in ("../project.git", "remotes/../peer", "/etc", "https://github.com/a/b"):
        request(branch="main", remote=remote)
        assert worktree(root, "fetch-remote", refused=True) == "invalid fixture remote"
    request(branch="main", transport="https")
    assert "git_credentials" in worktree(root, "fetch-remote", refused=True)
    for bad in ("", "-x", "a..b", "a/../b"):
        request(branch=bad)
        assert worktree(root, "fetch-remote", refused=True) == "invalid branch"

    # A second process holding the repository lock is respected.
    request(branch="main")
    with open(root / "locks/fixture__project.lock", "r+") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        assert worktree(root, "fetch-remote", refused=True) == "repository busy"
    assert worktree(root, "fetch-remote")["state"] == "current"


def contents(folder):
    rows = {}
    for path in sorted(folder.rglob("*")):
        info = path.lstat()
        rows[str(path.relative_to(folder))] = (info.st_mode, info.st_ino, path.read_bytes() if path.is_file() else None)
    return rows


def adoption(root):
    clones = root / "clones"
    clones.mkdir()

    def clone(name, origin="git@github.com:Fixture/Project.git"):
        path = clones / name
        path.mkdir()
        git(path, "init", "--quiet", "--template=", "--initial-branch=main")
        (path / "file.txt").write_text("kept\n")
        git(path, "add", "file.txt")
        git(path, "commit", "--quiet", "-m", "Existing work")
        git(path, "remote", "add", "origin", origin)
        (path / "file.txt").write_text("a person's unsaved edit\n")
        return path

    def adopt(name, refused=False):
        private(root, ".remote-request.json", dict(folder=f"clones/{name}"))
        return worktree(root, "adopt-remote", refused=refused)

    good = clone("good")
    before = contents(good)
    row = adopt("good")["checkout"]
    assert row["dirty"] and row["branch"] == "main" and row["head"] == git(good, "rev-parse", "HEAD")
    assert contents(good) == before
    assert adopt("good")["state"] == "adopted"
    clone("second")
    assert "another folder" in adopt("second", refused=True)

    clone("wrong", "https://github.com/fixture/elsewhere.git")
    assert "origin" in adopt("wrong", refused=True)
    ran = root / "ran"
    watched = clone("watched")
    git(watched, "config", "core.fsmonitor", f"touch {ran}; false")
    assert "settings" in adopt("watched", refused=True)
    hooked = clone("hooked")
    (hooked / ".git/hooks").mkdir()
    (hooked / ".git/hooks/post-checkout").write_text(f"#!/bin/sh\ntouch {ran}\n")
    assert "hooks" in adopt("hooked", refused=True)
    shared = clone("shared")
    (shared / ".git/objects/info").mkdir(exist_ok=True)
    (shared / ".git/objects/info/alternates").write_text(str(good / ".git/objects") + "\n")
    assert "shares its objects" in adopt("shared", refused=True)
    busy = clone("busy")
    (busy / ".git/index.lock").touch()
    assert "lock" in adopt("busy", refused=True) and (busy / ".git/index.lock").exists()
    (clones / "link").symlink_to(good)
    adopt("link", refused=True)
    assert not ran.exists() and contents(good) == before


def age(path, seconds):
    stamp = time.time() - seconds
    for item in [*path.rglob("*"), path] if path.is_dir() and not path.is_symlink() else [path]:
        os.utime(item, (stamp, stamp), follow_symlinks=False)


def disk(root):
    configure(root)
    linux = sys.platform.startswith("linux")
    temp = root / "temp"
    temp.mkdir()
    victim = root / "victim"
    victim.mkdir()
    (victim / "precious.txt").write_text("keep\n")

    def entry(name, seconds=2 * DAY, file="data.bin", size=65536):
        path = temp / name
        path.mkdir()
        (path / file).write_bytes(b"x" * size)
        age(path, seconds)
        return path

    def clean(**extra):
        private(root, ".disk-request.json", dict(dict(total=100 * GB, free=9 * GB, temps=["temp"], assume_free=True), **extra))
        return worktree(root, "clean-disk")

    # Another process of this user can be unreadable on a shared worker, so the
    # fixture vouches for its own folders. A user that is seen still counts.
    # The real probe, with nothing listed that could be removed.
    real = clean(total=0, free=0, temps=[])
    volume = os.statvfs(root)
    assert real["total"] == volume.f_blocks * volume.f_frsize and 0 < real["free_before"] <= real["total"]
    assert real["removed"] == [] and real["freed"] == 0

    old = entry("old")
    (old / "link").symlink_to(victim)
    age(old, 2 * DAY)
    entry("recent", 60)
    entry("signin", file="credentials.json")
    entry("shielded")
    entry(".hidden")
    checkout = entry("checkout")
    git(checkout, "init", "--quiet", "--template=")
    age(checkout, 2 * DAY)
    live = entry("live")
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(live / "s"))
    age(live, 2 * DAY)
    (temp / "outside").symlink_to(victim)
    used = entry("used")
    holder = subprocess.Popen([sys.executable, "-c", "import time; print(1, flush=True); time.sleep(60)"],
                              cwd=used, stdout=subprocess.PIPE)
    holder.stdout.readline()
    cache = root / "home/.cache/pip"
    cache.mkdir(parents=True)
    (cache / "wheel").write_bytes(b"x" * 4096)
    login = root / "home/.ssh/id_rsa"
    login.parent.mkdir()
    login.write_text("synthetic\n")
    age(root / "home", 2 * DAY)
    fake = root / "fake-docker"
    fake.write_text('#!/bin/sh\nprintf "%s " "$@" > docker-ran\n')
    fake.chmod(0o700)
    keep = ["temp/shielded"] if linux else ["temp/shielded", "temp/used"]
    common = dict(keep=keep, home="home", docker="fake-docker", parked=[dict(repository=NAME, task="task-1")])
    try:
        planned = clean(dry_run=True, **common)
        assert {row["path"] for row in planned["removed"]} == {"temp/old", "home/.cache/pip"} and old.exists()
        assert not (root / "docker-ran").exists()
        done = clean(**common)
    finally:
        holder.kill()
        holder.wait()
    assert done["level"] == "low" and done["docker"] == "pruned"
    assert {row["path"] for row in done["removed"]} == {"temp/old", "home/.cache/pip"}
    assert done["freed"] >= 65536 and done["free_after"] == done["free_before"] + done["freed"]
    assert {path.name for path in temp.iterdir()} == {
        "recent", "signin", "shielded", ".hidden", "checkout", "live", "outside", "used"}
    for reason in ("recent", "sign_in", "checkout", "live_entry", "link", "checkout_not_proven"):
        assert done["kept"].get(reason) == 1, (reason, done["kept"])
    assert ("in_use" in done["kept"]) == linux
    assert (victim / "precious.txt").read_text() == "keep\n" and login.exists() and not cache.exists()
    assert (root / "docker-ran").read_text() == "builder prune -af --filter until=1h "

    # Oldest first, and no more than the room that is needed.
    entry("aa-newer", 3 * DAY)
    entry("zz-oldest", 5 * DAY)
    some = clean(free=100 * GB // 100 * 35 - 4096, keep=keep + ["temp/used"])
    assert some["level"] == "daily" and [row["path"] for row in some["removed"]] == ["temp/zz-oldest"]
    assert some["docker"] == "off" and (temp / "aa-newer").exists()
    # Without a way to see who uses a folder, it stays.
    if not linux:
        assert clean(assume_free=False)["removed"] == [] and (temp / "aa-newer").exists()
    assert clean(free=90 * GB)["level"] == "none"
    for folder in ("../x", "/tmp", "temp/outside"):
        assert "detail" in json.loads(run_refused(root, folder))["error"]


def run_refused(root, folder):
    private(root, ".disk-request.json", dict(total=100 * GB, free=9 * GB, temps=[folder], assume_free=True))
    result = run(root, "worktree", "clean-disk", NAME)
    assert result.returncode == 1
    return result.stdout


def main():
    os.umask(0o077)
    for check in (credentials, crowd, shim, remotes, adoption, disk):
        with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as folder:
            root = Path(folder).resolve()
            (root / ".synthetic").touch(mode=0o600)
            check(root)
            print(json.dumps({"check": check.__name__, "ok": True}))


if __name__ == "__main__":
    main()
