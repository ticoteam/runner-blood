"""Real Git over HTTPS through the runner's credentials, against github.com on loopback.

    python3 tests/real_os_git.py RUNNER [TICO_SOURCE]

It starts itself again in a network namespace that has nothing but a loopback
device. In there github.com is this computer, a throwaway authority signs for
it, and `git http-backend` serves bare repositories. The runner and its
credential helper are the ones that would reach GitHub."""
import base64
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import ssl
import subprocess
import sys
import tempfile
import threading

from real_os import CLOUD_KEYS, GIT_TOKEN, Quiet, call, hosted, suite
from real_os_disk import commit, git

INNER = "REAL_OS_GIT_FOLDER"
ENTER = """set -euo pipefail
work=$1 uid=$2 gid=$3; shift 3
ip link set lo up
sysctl -qw net.ipv4.ip_unprivileged_port_start=0
mount --bind "$work/hosts" /etc/hosts
mount --bind "$work/trust.pem" /etc/ssl/certs/ca-certificates.crt
exec setpriv --reuid "$uid" --regid "$gid" --init-groups "$@"
"""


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
        kept = [f"{key}={os.environ[key]}" for key in ("HOME", "PATH", "GITHUB_ACTIONS", "RUNNER_ENVIRONMENT", *CLOUD_KEYS)
                if key in os.environ]
        done = subprocess.run(["/usr/bin/sudo", "-n", "/usr/bin/unshare", "--net", "--mount", "/bin/bash", "-c", ENTER, "enter",
                               folder, str(os.getuid()), str(os.getgid()), "/usr/bin/env", *kept, f"{INNER}={folder}",
                               sys.executable, "-B", *sys.argv])
        raise SystemExit(done.returncode)


class GitHub(BaseHTTPRequestHandler):
    """git http-backend behind a token."""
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
        self.wfile.write(data)

    do_POST = do_GET


class Site:
    def __init__(self, folder):
        self.root, self.requests, self.tokens = folder / "sites", [], {GIT_TOKEN: {"acme/one"}}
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


TURN = """set -u
export GIT_AUTHOR_NAME=Bot GIT_AUTHOR_EMAIL=bot.invalid GIT_COMMITTER_NAME=Bot GIT_COMMITTER_EMAIL=bot.invalid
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
git push origin HEAD:refs/heads/task 2>err; say rejected $?; grep -cF '! [rejected]' err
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
        assert lines[:-1] == ["clone 0", "push 0", "again 0", "fetch 0", "hidden 128", "rejected 1", "1", "refetch 0", "1"], row
        # A tool that asks nobody finds the turn's own token under the two usual names, and nowhere else.
        suite.expect(lines[-1] == "2", "a turn's environment holds its GitHub token under another number of names than two")
        assert git(bare, "rev-parse", "task") == theirs and git(bare, "rev-parse", "main") == rewritten != big
        seen = SITE.seen()
        assert not [each for each in seen if each[3] == "bad"], [each for each in seen if each[3] == "bad"]
        assert not [each for each in seen if "hidden" in each[1] and each[3] != "none"], "a token was offered for a hidden repository"
        everything = bench.said() + json.dumps([bench.events, bench.completions])
        assert GIT_TOKEN not in everything, "the token was published"
        bench.stop()


if __name__ == "__main__":
    hosted()
    if INNER not in os.environ:
        enter()
    devices = [line.split(":")[0].strip() for line in Path("/proc/net/dev").read_text().splitlines()[2:]]
    assert devices == ["lo"], f"this computer has a network: {devices}"
    this = suite()
    SITE = Site(Path(os.environ[INNER]))
    this.run(whole_turn)
    assert not SITE.errors, SITE.errors[:2]
