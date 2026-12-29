"""Real Git over HTTPS through the runner's credentials, against github.com on loopback.

    python3 tests/real_os_git.py RUNNER [TICO_SOURCE]

It starts itself again in a network namespace that has nothing but a loopback
device. In there github.com is this computer, a throwaway authority signs for
it, and `git http-backend` serves bare repositories. The runner, its https
transport and its credential helper are the ones that would reach GitHub."""
import base64
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time

from real_os import GIT_TOKEN, Quiet, call, eventually, hosted, suite

INNER = "REAL_OS_GIT_FOLDER"
GIT = dict(PATH="/usr/bin:/bin", HOME="/dev/null", LC_ALL="C", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
           GIT_TERMINAL_PROMPT="0", GIT_AUTHOR_NAME="Fixture", GIT_COMMITTER_NAME="Fixture",
           GIT_AUTHOR_EMAIL="fixture@example.invalid", GIT_COMMITTER_EMAIL="fixture@example.invalid")
ENTER = """set -euo pipefail
work=$1 uid=$2 gid=$3; shift 3
ip link set lo up
sysctl -qw net.ipv4.ip_unprivileged_port_start=0
mount --bind "$work/hosts" /etc/hosts
mount --bind "$work/trust.pem" /etc/ssl/certs/ca-certificates.crt
exec setpriv --reuid "$uid" --regid "$gid" --init-groups "$@"
"""


def git(where, *words, check=True):
    return call("/usr/bin/git", "-C", where, *words, check=check, env=GIT).stdout.strip()


def enter():
    """Certificates, then this program again where github.com is here."""
    with tempfile.TemporaryDirectory(prefix="real-os-git-", dir="/tmp") as name:
        folder = Path(name)
        folder.chmod(0o755)
        (folder / "ext").write_text("subjectAltName=DNS:github.com\nextendedKeyUsage=serverAuth\n")
        ca = ["-days", "2", "-subj", "/CN=Synthetic test authority"]
        call("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", folder / "ca.key", "-out", folder / "ca.pem", *ca)
        call("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-keyout", folder / "host.key", "-out", folder / "host.csr",
             "-subj", "/CN=github.com")
        call("openssl", "x509", "-req", "-in", folder / "host.csr", "-CA", folder / "ca.pem", "-CAkey", folder / "ca.key",
             "-CAcreateserial", "-days", "2", "-extfile", folder / "ext", "-out", folder / "host.pem")
        (folder / "trust.pem").write_bytes((folder / "ca.pem").read_bytes())
        (folder / "hosts").write_text(f"127.0.0.1 localhost github.com {os.uname().nodename}\n")
        kept = [f"{key}={os.environ[key]}" for key in ("HOME", "PATH", "GITHUB_ACTIONS", "RUNNER_ENVIRONMENT") if key in os.environ]
        done = subprocess.run(["/usr/bin/sudo", "-n", "/usr/bin/unshare", "--net", "--mount", "/bin/bash", "-c", ENTER, "enter",
                               folder, str(os.getuid()), str(os.getgid()), "/usr/bin/env", *kept, f"{INNER}={folder}",
                               sys.executable, "-B", *sys.argv])
        raise SystemExit(done.returncode)


class GitHub(BaseHTTPRequestHandler):
    """git http-backend behind a token, with ways to go wrong."""
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *args):
        pass

    def body(self):
        if self.headers.get("Transfer-Encoding") != "chunked":
            return self.rfile.read(int(self.headers.get("Content-Length", 0)))
        parts = []
        while size := int(self.rfile.readline().split(b";")[0], 16):
            parts.append(self.rfile.read(size))
            self.rfile.readline()
        self.rfile.readline()
        return b"".join(parts)

    def do_GET(self):
        site = self.server.site
        body = self.body()
        path, _, query = self.path.partition("?")
        repository = "/".join(path.split("/")[1:3]).removesuffix(".git").lower()
        given = self.headers.get("Authorization", "").removeprefix("Basic ")
        user, _, token = base64.b64decode(given).decode().partition(":") if given else ("", "", "")
        allowed = user == "x-access-token" and repository in site.tokens.get(token, ())
        site.requests.append((self.command, path, query, "none" if not given else "good" if allowed else "bad"))
        if not allowed:
            self.send_response(401 if not given else 404)
            self.send_header("WWW-Authenticate", 'Basic realm="GitHub"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if site.before_push and query == "service=git-receive-pack":
            action, site.before_push = site.before_push, None
            action()
        env = dict(PATH="/usr/bin:/bin", GIT_PROJECT_ROOT=str(site.root), GIT_HTTP_EXPORT_ALL="1", PATH_INFO=path,
                   QUERY_STRING=query, REQUEST_METHOD=self.command, REMOTE_USER="fixture", REMOTE_ADDR="127.0.0.1",
                   CONTENT_TYPE=self.headers.get("Content-Type", ""), CONTENT_LENGTH=str(len(body)),
                   GIT_PROTOCOL=self.headers.get("Git-Protocol", ""), GIT_CONFIG_NOSYSTEM="1", HOME="/dev/null",
                   HTTP_CONTENT_ENCODING=self.headers.get("Content-Encoding", ""))
        done = subprocess.run(["/usr/bin/git", "http-backend"], input=body, env=env, capture_output=True, timeout=60)
        head, _, data = done.stdout.partition(b"\r\n\r\n")
        fields = [row.split(": ", 1) for row in head.decode().split("\r\n")]
        status = next((int(value.split()[0]) for key, value in fields if key == "Status"), 200)
        self.send_response(status)
        for key, value in fields:
            if key != "Status":
                self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if site.cut and len(data) > site.cut:
            self.wfile.write(data[:site.cut])
            self.wfile.flush()
            site.cuts += 1
            if site.stall:
                site.stalled.set()
                site.resume.wait(60)
            self.close_connection = True
            return
        self.wfile.write(data)

    do_POST = do_GET


class Site:
    def __init__(self, folder):
        self.root, self.requests, self.tokens = folder / "sites", [], {GIT_TOKEN: {"acme/one"}, "synthetic-project-token": {"fixture/project"}}
        self.before_push, self.cut, self.cuts, self.stall = None, 0, 0, False
        self.stalled, self.resume = threading.Event(), threading.Event()
        self.server = Quiet(("127.0.0.1", 443), GitHub)
        self.server.site, self.server.bench, self.errors = self, self, []
        tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        tls.load_cert_chain(folder / "host.pem", folder / "host.key")
        self.server.socket = tls.wrap_socket(self.server.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": .05}, daemon=True).start()

    def bare(self, name):
        path = self.root / f"{name}.git"
        path.mkdir(parents=True)
        git(path, "init", "--quiet", "--bare", "--initial-branch=main")
        return path

    def seen(self):
        """What was asked for since the last look."""
        rows, self.requests[:] = list(self.requests), []
        return rows


SITE = None


def commit(where, name, size=0, message=None):
    (where / name).write_bytes(os.urandom(size) if size else f"{name}\n".encode())
    git(where, "add", name)
    git(where, "commit", "--quiet", "-m", message or f"Add {name}")
    return git(where, "rev-parse", "HEAD")


TURN = """set -u
git() { command git -c user.name=Bot -c user.email=bot@example.invalid "$@"; }
cd @/work && rm -rf clone && mkdir -p clone && cd clone
say() { echo "$1 $2"; { echo "$1 $2"; cat err 2>/dev/null; } >> @/progress; }
git clone --quiet https://github.com/acme/one.git one 2>err; say clone $?
cd one
echo work > work.txt; git add work.txt; git commit --quiet -m "Bot work"
git push --quiet origin HEAD:refs/heads/task 2>err; say push $?
git push --quiet origin HEAD:refs/heads/task 2>err; say again $?
git fetch --quiet origin; say fetch $?
git clone --quiet https://github.com/acme/hidden.git ../hidden 2>err; say hidden $?; cat err >&2
touch @/pids/pushed
while [ ! -e @/pids/moved ]; do sleep .1; done
echo more > more.txt; git add more.txt; git commit --quiet -m "More bot work"
git push origin HEAD:refs/heads/task 2>err; say rejected $?; grep -c 'rejected' err
git fetch origin 2>err; say refetch $?; grep -c 'forced update' err
grep -rlF "$NEEDLE" .git @/work 2>/dev/null; env | grep -cF "$NEEDLE"
true
"""


def whole_turn(suite):
    """A turn clones, pushes, is rejected and sees a rewritten branch, with a token it never sees at rest."""
    bare = SITE.bare("acme/one")
    SITE.bare("acme/hidden")
    with suite.bench() as bench:
        peer = bench.root / "peer"
        git(bench.root, "clone", "--quiet", str(bare), "peer")
        git(peer, "checkout", "--quiet", "-B", "main")
        first = commit(peer, "readme.txt")
        big = commit(peer, "big.bin", 3 << 20)
        git(peer, "push", "--quiet", "origin", "main")
        bench.script("work", TURN.replace('"$NEEDLE"', "'synthetic'" + GIT_TOKEN.removeprefix("synthetic")))
        bench.start()
        SITE.seen()
        attempt = bench.send("work")
        bench.wait(lambda: (bench.root / "pids/pushed").exists(), 120, "the turn's first push")
        progress = (bench.root / "progress").read_text()
        assert "\npush 0\n" in progress, progress
        assert git(bare, "log", "-1", "--format=%an %s", "task") == "Bot Bot work"
        # Somebody else puts a commit on the bot's branch and rewrites main.
        git(peer, "fetch", "--quiet", "origin", "task")
        git(peer, "checkout", "--quiet", "-B", "task", "FETCH_HEAD")
        theirs = commit(peer, "theirs.txt")
        git(peer, "push", "--quiet", "origin", "task")
        git(peer, "checkout", "--quiet", "main")
        git(peer, "reset", "--quiet", "--hard", first)
        rewritten = commit(peer, "other.txt")
        git(peer, "push", "--quiet", "--force", "origin", "main")
        (bench.root / "pids/moved").write_text("0")
        done = bench.ended(attempt)
        assert done["outcome"] == "completed", done
        row = json.loads((bench.root / "journal/work").read_text())
        lines = row["out"].splitlines()
        assert lines == ["clone 0", "push 0", "again 0", "fetch 0", "hidden 128", "rejected 1", "1", "refetch 0", "1", "0"], row
        assert git(bare, "rev-parse", "task") == theirs and git(bare, "rev-parse", "main") == rewritten != big
        seen = SITE.seen()
        assert not [each for each in seen if each[3] == "bad"], [each for each in seen if each[3] == "bad"]
        assert not [each for each in seen if "hidden" in each[1] and each[3] != "none"], "a token was offered for a hidden repository"
        everything = bench.said() + json.dumps([bench.events, bench.completions])
        assert GIT_TOKEN not in everything, "the token was published"
        bench.stop()


@contextmanager
def fixture(suite):
    """The fixture folder that Blood's worktree commands run in, with their credential socket."""
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as name:
        root = Path(name).resolve()
        (root / ".synthetic").touch(mode=0o600)
        # Git starts the helper in the repository, and a fixture accepts only its own root.
        program = root / "helper"
        program.write_text(f'#!/bin/sh\ncd "{root}" && exec "{suite.runner}" "$@"\n')
        program.chmod(0o700)

        def private(file, value):
            (root / file).write_text(json.dumps(value))
            (root / file).chmod(0o600)

        def ask(action, task="task-1", refused=False, start=False, **request):
            private(".remote-request.json", dict(transport="https", program=str(program), socket=str(root / "cred.sock"),
                                                 bot="b1", **request))
            words = [suite.runner, "worktree", action, "fixture/project", task]
            env = {**GIT, "HUB_TOKEN": "bearer-one"}
            if start:
                return subprocess.Popen(words, cwd=root, env=env, stdout=subprocess.PIPE, text=True)
            done = subprocess.run(words, cwd=root, env=env, capture_output=True, text=True, timeout=100)
            assert "synthetic-project-token" not in done.stdout + done.stderr
            row = json.loads(done.stdout)
            assert ("error" in row) == refused, (action, row, done.stderr[-800:])
            return row["error"]["detail"] if refused else row

        private("runner.json", dict(url="http://127.0.0.1:9", token="synthetic", runner_id="r1", git_credentials="socket"))
        private(".credential-service.json", dict(requests=64, timeout_ms=60000, grants=[
            dict(attempt="bearer-one", token="", tokens=[dict(token="synthetic-project-token", repositories=["fixture/project"])])]))
        service = subprocess.Popen([suite.runner, "worktree", "credential-serve", "fixture/project"], cwd=root, env=GIT,
                                   stdout=subprocess.DEVNULL)
        try:
            eventually(lambda: (root / "cred.sock").exists(), 20, "the credential socket")
            time.sleep(.2)
            yield root, ask
        finally:
            service.kill()
            service.wait()


def transport(suite):
    """The runner's own fetch and push: rejected, raced, rewritten and refused work is never overwritten."""
    bare = SITE.bare("fixture/project")
    with fixture(suite) as (root, ask):
        for action in ("sync", "add"):
            call(suite.runner, "worktree", action, "fixture/project", "task-1", cwd=root, env=GIT)
        base, lane = root / "repos/fixture__project", root / "tasks/task-1/fixture__project"
        git(base, "push", "--quiet", str(bare), "main:refs/heads/main")
        settings = (base / ".git/config").read_bytes()
        SITE.seen()
        first = ask("fetch-remote", branch="main")
        assert first["head"] == git(bare, "rev-parse", "main") and not first["rewritten"]
        assert {row[3] for row in SITE.seen()} == {"none", "good"}, "the first answer was not a request for a password"
        assert ask("fetch-remote", branch="main")["state"] == "current"
        assert "failed" in ask("fetch-remote", branch="nowhere", refused=True)

        head = commit(lane, "new.bin", 2 << 20)
        pushed = ask("push-remote")
        branch = pushed["branch"]
        assert pushed["state"] == "pushed" and git(bare, "rev-parse", branch) == head
        assert ask("push-remote")["state"] == "current"

        peer = root / "peer"
        git(root, "clone", "--quiet", "--branch", branch, str(bare), "peer")
        theirs = commit(peer, "theirs.txt")
        git(peer, "push", "--quiet", "origin", branch)
        commit(lane, "mine.txt")
        assert "commits this checkout does not" in ask("push-remote", refused=True)
        assert git(bare, "rev-parse", branch) == theirs

        # The branch moves after the runner looked and before it writes.
        git(lane, "fetch", "--quiet", str(bare), branch)
        git(lane, "merge", "--quiet", "--no-edit", "FETCH_HEAD")
        raced = []

        def race():
            raced.append(commit(peer, "raced.txt"))
            git(peer, "push", "--quiet", "origin", branch)
        SITE.before_push = race
        assert "remote git push failed" in ask("push-remote", refused=True)
        assert raced and git(bare, "rev-parse", branch) == raced[0], "the push overwrote a commit it had not seen"

        # The server's own rule refuses it.
        git(lane, "fetch", "--quiet", str(bare), branch)
        git(lane, "merge", "--quiet", "--no-edit", "FETCH_HEAD")
        hook = bare / "hooks/pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho protected >&2\nexit 1\n")
        hook.chmod(0o755)
        assert "remote git push failed" in ask("push-remote", refused=True)
        assert git(bare, "rev-parse", branch) == raced[0]
        hook.unlink()
        assert ask("push-remote")["state"] == "pushed"

        # Somebody rewrites main. The runner says so and moves nothing local.
        local = git(base, "rev-parse", "main")
        git(peer, "fetch", "--quiet", "origin", "main")
        git(peer, "checkout", "--quiet", "--orphan", "fresh")
        rewritten = commit(peer, "fresh.txt")
        git(peer, "push", "--quiet", "--force", "origin", "fresh:main")
        row = ask("fetch-remote", branch="main")
        assert row["rewritten"] is True and row["head"] == rewritten and row["before"] == first["head"], row
        assert git(base, "rev-parse", "main") == local
        assert (base / ".git/config").read_bytes() == settings, "a fetch or push changed the repository's settings"
        SITE.tokens["synthetic-project-token"] = set()
        assert "remote git" in ask("fetch-remote", branch="main", refused=True)
        SITE.tokens["synthetic-project-token"] = {"fixture/project"}


def interrupted(suite):
    """A fetch that breaks half way, or whose runner is killed, leaves the repository as it was and works again."""
    bare = SITE.root / "fixture/project.git"
    with fixture(suite) as (root, ask):
        call(suite.runner, "worktree", "sync", "fixture/project", "task-1", cwd=root, env=GIT)
        base = root / "repos/fixture__project"
        first = ask("fetch-remote", branch="main")["head"]
        peer = root / "peer"
        git(root, "clone", "--quiet", str(bare), "peer")
        head = commit(peer, "large.bin", 8 << 20)
        git(peer, "push", "--quiet", "origin", "HEAD:main")
        tracking = "refs/remotes/origin/main"

        def sound(at):
            assert git(base, "rev-parse", tracking) == at
            git(base, "fsck", "--connectivity-only", "--no-dangling")
            assert not [str(path) for path in (base / ".git").rglob("*.lock")], "a lock was left behind"

        SITE.cut, SITE.cuts = 1 << 20, 0
        assert "remote git fetch failed" in ask("fetch-remote", branch="main", refused=True)
        assert SITE.cuts == 1
        sound(first)

        SITE.stall = True
        process = ask("fetch-remote", branch="main", start=True)
        assert SITE.stalled.wait(60), "the fetch never started"
        time.sleep(1)
        process.send_signal(signal.SIGKILL)
        process.wait()
        SITE.resume.set()
        SITE.cut, SITE.stall = 0, False
        time.sleep(1)
        sound(first)
        assert ask("fetch-remote", branch="main")["head"] == head
        sound(head)
        left = [path.name for path in (base / ".git/objects/pack").glob("tmp_*")]
        return f"works again; {len(left)} unfinished packs left for git gc" if left else None


if __name__ == "__main__":
    hosted()
    if INNER not in os.environ:
        enter()
    devices = [line.split(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]]
    assert devices == ["lo"], f"this computer has a network: {devices}"
    this = suite()
    SITE = Site(Path(os.environ[INNER]))
    this.run(*([whole_turn] if this.rust else [whole_turn, transport, interrupted]))
    assert not SITE.errors, SITE.errors[:2]
