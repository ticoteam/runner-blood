#!/usr/bin/env python3
"""The repositories a company gave its bots, cloned on their computer ahead of time.

The hub is synthetic. GitHub is a server here with a certificate made for this run,
which Git reaches through a proxy, so the runner clones from https://github.com with
the token that the hub lent and nothing leaves this computer."""
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time

RUNNER = Path(sys.argv[1]).resolve()
TOKEN, LENT = "synthetic-runner-token", "synthetic-github-token"
DAY = 86400
ANA = ("-c", "user.name=Ana", "-c", "user.email=ana@acme.example")


class GitHub(BaseHTTPRequestHandler):
    """Git's own server program, for whoever shows the lent token."""

    def log_message(self, *args):
        pass

    def do_GET(self):
        path, _, query = self.path.partition("?")
        told = base64.b64decode(self.headers.get("Authorization", "Basic ").split(" ", 1)[1]).decode()
        self.server.asked.append((path, told))
        if told != "x-access-token:" + LENT:
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="GitHub"')
            self.send_header("Content-Length", "0")
            return self.end_headers()
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        env = dict(PATH="/usr/bin:/bin", HOME="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_PROJECT_ROOT=str(self.server.root),
                   GIT_HTTP_EXPORT_ALL="1", PATH_INFO=path, QUERY_STRING=query, REQUEST_METHOD=self.command,
                   CONTENT_TYPE=self.headers.get("Content-Type", ""), CONTENT_LENGTH=str(len(body)),
                   HTTP_CONTENT_ENCODING=self.headers.get("Content-Encoding", ""), GIT_PROTOCOL=self.headers.get("Git-Protocol", ""))
        done = subprocess.run(["/usr/bin/git", "http-backend"], input=body, env=env, capture_output=True, timeout=60)
        head, _, answer = done.stdout.partition(b"\r\n\r\n")
        rows = [line.split(": ", 1) for line in head.decode().split("\r\n") if ": " in line]
        status = next((int(value.split()[0]) for name, value in rows if name == "Status"), 200)
        self.send_response(status)
        for name, value in rows:
            if name != "Status":
                self.send_header(name, value)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    do_POST = do_GET


class Proxy(BaseHTTPRequestHandler):
    """Every https address leads to the server above."""

    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        assert self.path == "github.com:443", self.path
        with socket.create_connection(("127.0.0.1", self.server.behind)) as far:
            self.send_response(200)
            self.end_headers()

            def pump(one, other):
                try:
                    while data := one.recv(65536):
                        other.sendall(data)
                    other.shutdown(socket.SHUT_WR)
                except OSError:
                    pass
            back = threading.Thread(target=pump, args=(far, self.connection), daemon=True)
            back.start()
            pump(self.connection, far)
            back.join(30)
        self.close_connection = True


class API(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        path = self.path.split("?")[0].removeprefix("/api/v2/")
        hub = self.server
        status, answer = 404, {}
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            status = 401
        elif path == "runners/me/repositories":
            status, answer = (200, dict(repositories=hub.listed, configured=True)) if hub.listed is not None else (503, {})
        elif path == "runners/me/repositories/token":
            status, answer = 200, dict(token=LENT, repositories=hub.lends if hub.lends is not None else [r["full_name"] for r in hub.listed])
        elif path == "tasks/offline/worktrees":
            status, answer = 200, dict(link_id="offline-link", path="tasks/offline/site", branch="tico/offline", state="pending")
        elif path == "tasks/offline/links/offline-link" and self.command == "PATCH":
            hub.link_reports.append(body)
            status = 200
        elif path == "runner-credential-migration":
            status, answer = 200, dict(bots=[])
        elif path == "runners/assignments":
            status, answer = 200, hub.bots
        elif path == "runners/eligible":
            status, answer = 200, []
        elif path == "github/token":
            # Without a token a bot's own repository is reached with this computer's access.
            status, answer = 200, dict(configured=False)
            if body.get("bot") == "fin":
                ends = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 3600))
                answer = dict(configured=True, token=LENT, expires_at=ends, repository="acme/bot-fin",
                              tokens=[dict(token=LENT, repositories=["acme/bot-fin"], expires_at=ends)])
        elif path == "config":
            status = 200
        elif path == "runners/heartbeat":
            hub.beats.append(body)
            status = 200
        elif path == "jobs/claim":
            status, answer = 200, dict(attempt=None)
        text = json.dumps(answer).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(text)))
        self.end_headers()
        self.wfile.write(text)

    do_POST = do_GET

    def do_PATCH(self):
        assert self.path == "/api/v2/tasks/offline/links/offline-link"
        self.do_GET()


def serve(kind, **more):
    server = ThreadingHTTPServer(("127.0.0.1", 0), kind)
    server.daemon_threads = True
    for name, value in more.items():
        setattr(server, name, value)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class World:
    def __init__(self, root):
        self.root, self.work, self.state = root, root / "work", root / "registration"
        for folder in ("work", "home", "github", "elsewhere"):
            (root / folder).mkdir()
        self.state.mkdir(mode=0o700)
        (root / "tls.cnf").write_text("[req]\ndistinguished_name=n\nx509_extensions=e\nprompt=no\n[n]\nCN=github.com\n"
                                      "[e]\nsubjectAltName=DNS:github.com\nbasicConstraints=critical,CA:TRUE\n")
        subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-config", root / "tls.cnf",
                        "-keyout", root / "tls.key", "-out", root / "tls.pem"], check=True, capture_output=True)
        self.github = serve(GitHub, root=root / "github", asked=[])
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(root / "tls.pem", root / "tls.key")
        self.github.socket = context.wrap_socket(self.github.socket, server_side=True)
        proxy = serve(Proxy, behind=self.github.server_port)
        self.hub = serve(API, link_reports=[], listed=[], lends=None, beats=[], bots=[])
        self.env = dict(HOME=str(root / "home"), PATH="/usr/bin:/bin", LANG="C.UTF-8", USER="tester", LOGNAME="tester", TICO_FIXTURE_GITHUB="http://127.0.0.1:9",
                        HTTPS_PROXY=f"http://127.0.0.1:{proxy.server_port}", https_proxy=f"http://127.0.0.1:{proxy.server_port}",
                        GIT_SSL_CAINFO=str(root / "tls.pem"))
        self.url = f"http://127.0.0.1:{self.hub.server_port}"

    def git(self, *words, cwd, umask=-1):
        return subprocess.run(["/usr/bin/git", *ANA, *map(str, words)], cwd=cwd, env={**self.env, "GIT_CONFIG_NOSYSTEM": "1"}, check=True,
                              capture_output=True, text=True, timeout=60, umask=umask).stdout.strip()

    def publish(self, name, branch="main", empty=False):
        """A repository on GitHub and the folder that its commits come from."""
        remote, folder = self.root / "github" / f"{name}.git", self.root / "elsewhere" / name
        folder.mkdir(parents=True)
        self.git("init", "-q", "--bare", "-b", branch, remote, cwd=folder)
        self.git("init", "-q", "-b", branch, cwd=folder)
        self.git("remote", "add", "origin", remote, cwd=folder)
        return folder if empty else self.push(folder, "README.md", branch) and folder

    def push(self, folder, name, branch="main"):
        (folder / name).write_text(name + "\n")
        self.git("add", "-A", cwd=folder)
        self.git("commit", "-q", "-m", "Add " + name, cwd=folder)
        self.git("push", "-q", "origin", branch, cwd=folder)
        return self.git("rev-parse", "HEAD", cwd=folder)

    def base(self, name):
        return self.work / "repos" / name.lower().replace("/", "__")

    def look(self, fresh=False):
        """One pass, as the run loop starts it. The answer is what the hub would be told last."""
        ask = dict(url=self.url, token=TOKEN, workspace=str(self.work), fresh=fresh)
        # The live supervisor sets umask(077) before it creates private mirrors.
        done = subprocess.run([RUNNER, "repository-pass"], cwd=self.state, env=self.env, umask=0o077, input=json.dumps(ask), capture_output=True,
                              text=True, timeout=120)
        assert done.returncode == 0, (done.stdout, done.stderr)
        assert LENT not in done.stdout + done.stderr and TOKEN not in done.stdout + done.stderr
        told = json.loads(done.stdout.splitlines()[-1])
        return {r["full_name"]: r for r in told["repositories"]} if told["repositories"] is not None else None, told["more"]

    def notes(self):
        return json.loads((self.state / "repositories.json").read_text())

    def note(self, name, **more):
        rows = self.notes()
        for key, value in more.items():
            rows[name].pop(key, None)
            if value is not None:
                rows[name][key] = value
        (self.state / "repositories.json").write_text(json.dumps(rows))


def ahead(world):
    web, api = world.publish("Acme/Web"), world.publish("acme/api", "trunk")
    world.publish("acme/new", empty=True)
    # The hub still has the old name of one default branch and does not know the other's.
    world.hub.listed = [dict(full_name="Acme/Web", default_branch="main", size_kb=10), dict(full_name="acme/api", default_branch="master"),
                        dict(full_name="acme/new", default_branch=None)]
    seen, more = world.look()
    for _ in range(2):
        assert more, seen
        seen, more = world.look()
    assert not more, seen
    assert [seen[n]["state"] for n in ("Acme/Web", "acme/api", "acme/new")] == ["cloned", "cloned", "cloning"], seen
    assert "error" not in seen["acme/new"] and seen["Acme/Web"]["last_fetch"].endswith("Z") and seen["Acme/Web"]["size_mb"] >= 0, seen
    base = world.base("Acme/Web")
    assert world.git("rev-parse", "origin/HEAD", cwd=base) == world.git("rev-parse", "HEAD", cwd=web)
    assert world.git("rev-parse", "--abbrev-ref", "origin/HEAD", cwd=world.base("acme/api")) == "origin/trunk"
    assert json.loads((base / ".git/tico-managed").read_text()) == dict(full_name="Acme/Web")
    assert LENT not in (base / ".git/config").read_text() and LENT not in (world.state / "repositories.json").read_text()

    # Not again within fifteen minutes, and then the new commit is there.
    head = world.push(web, "two.md")
    asked = len(world.github.asked)
    world.look()
    assert len(world.github.asked) == asked and world.git("rev-parse", "origin/main", cwd=base) != head
    world.note("acme/web", attempted_at=time.time() - 1000, fetched_at=time.time() - 1000)
    world.look()
    assert world.git("rev-parse", "origin/main", cwd=base) == head
    print("PASS cloned ahead and kept current")


def refused(world):
    world.publish("acme/closed")
    world.hub.listed.append(dict(full_name="acme/closed", default_branch="main"))
    world.hub.lends = ["Acme/Web"]
    seen, _ = world.look()
    assert seen["acme/closed"]["state"] == "failed" and "not installed on it" in seen["acme/closed"]["error"], seen
    assert seen["acme/closed"]["error"].endswith("Retrying in 5 minutes, or restart the computer's runner to retry now"), seen
    world.hub.lends = None
    seen, _ = world.look()
    assert seen["acme/closed"]["state"] == "failed", "it did not wait"
    # Somebody's folder is in its place.
    world.base("acme/closed").mkdir()
    (world.base("acme/closed") / "mine.txt").write_text("mine\n")
    seen, _ = world.look(fresh=True)
    assert "left as it is" in seen["acme/closed"]["error"] and (world.base("acme/closed") / "mine.txt").exists(), seen
    (world.base("acme/closed") / "mine.txt").unlink()
    world.base("acme/closed").rmdir()
    # A person's own clone of it is used and stays theirs.
    world.git("clone", "-q", world.root / "github/acme/closed.git", world.base("acme/closed"), cwd=world.root)
    world.git("remote", "set-url", "origin", "https://github.com/acme/closed.git", cwd=world.base("acme/closed"))
    seen, _ = world.look(fresh=True)
    assert seen["acme/closed"]["state"] == "cloned" and "error" not in seen["acme/closed"], seen
    assert world.notes()["acme/closed"]["adopted"] is True
    # One that needs more room than there is.
    world.hub.listed.append(dict(full_name="acme/huge", default_branch="main", size_kb=10**9))
    seen, _ = world.look()
    assert seen["acme/huge"]["state"] == "disk_low" and "Not enough disk to clone acme/huge" in seen["acme/huge"]["error"], seen
    world.hub.listed.pop()
    print("PASS failures wait, and nobody's folder is touched")


def unused(world):
    web, api, closed = (world.base(n) for n in ("acme/web", "acme/api", "acme/closed"))
    # Without the list nothing is said and nothing is counted as unused.
    kept, world.hub.listed = world.hub.listed, None
    assert world.look()[0] is None and all("left_at" not in row for row in world.notes().values())
    world.hub.listed = []
    seen, _ = world.look()
    assert web.exists() and seen["Acme/Web"]["state"] == "cloned", seen
    old = time.time() - 31 * DAY
    for name in ("acme/api", "acme/closed"):
        world.note(name, left_at=time.time() - 29 * DAY)
    world.note("acme/web", left_at=old)

    def stays(why):
        seen, _ = world.look()
        assert web.exists() and why in seen["Acme/Web"]["error"] and seen["Acme/Web"]["state"] == "cloned", (why, seen)
    world.git("worktree", "add", "-q", "-b", "tico/one", world.work / "tasks-one", "origin/main", cwd=web)
    stays("kept: 1 task worktrees")
    (world.work / "tasks-one/three.md").write_text("three\n")
    world.git("add", "-A", cwd=world.work / "tasks-one")
    world.git("commit", "-q", "-m", "Not pushed", cwd=world.work / "tasks-one")
    world.git("worktree", "remove", world.work / "tasks-one", cwd=web)
    stays("kept: local branches with unpublished commits")
    world.git("branch", "-q", "-D", "tico/one", cwd=web)
    (web / "draft.md").write_text("draft\n")
    stays("kept: uncommitted or untracked files")
    (web / "draft.md").unlink()
    inside = subprocess.Popen(["/bin/sleep", "60"], cwd=web)
    try:
        stays("kept: a program works in it")
    finally:
        inside.kill()
        inside.wait()
    seen, _ = world.look()
    assert not web.exists() and seen["Acme/Web"]["state"] == "removed" and "error" not in seen["Acme/Web"], seen
    assert api.exists() and closed.exists(), "one went before its thirty days"
    assert "Acme/Web" not in world.look()[0], "it was told twice"
    # Back on the list: the days begin again.
    world.hub.listed = [r for r in kept if r["full_name"] == "acme/api"]
    world.look()
    assert "left_at" not in world.notes()["acme/api"]
    world.note("acme/closed", left_at=old)
    seen, _ = world.look()
    assert (closed / "README.md").exists() and not (closed / ".git/tico-managed").exists() and seen["acme/closed"]["state"] == "removed", seen
    # Markers speak for clones that the notes lost.
    (world.state / "repositories.json").unlink()
    world.hub.listed = []
    seen, _ = world.look()
    assert seen["acme/api"]["state"] == "cloned" and world.notes()["acme/api"]["left_at"] > time.time() - 60, seen
    print("PASS unused clones go after thirty days, and never with work in them")


def reported(world):
    """The whole runner: it clones by itself and its heartbeat says so."""
    world.publish("acme/live")
    world.hub.listed = [dict(full_name="acme/live", default_branch="main")]
    # A bot's commit from before the start, which no turn of it pushed.
    world.publish("acme/bot-ops")
    remote, home = world.root / "github/acme/bot-ops.git", world.work / "bot-ops"
    world.git("clone", "-q", remote, home, cwd=world.root)
    (home / "AGENTS.md").write_text("# Ops\n")
    world.git("add", "-A", cwd=home)
    world.git("commit", "-q", "-m", "Left here", cwd=home)
    left = world.git("rev-parse", "HEAD", cwd=home)
    # A bot whose folder lost its instructions in a commit of its own.
    source = world.publish("acme/bot-fin")
    world.push(source, "AGENTS.md")
    fin = world.work / "bot-fin"
    world.git("clone", "-q", world.root / "github/acme/bot-fin.git", fin, cwd=world.root)
    world.git("remote", "set-url", "origin", "https://github.com/acme/bot-fin.git", cwd=fin)
    world.git("rm", "-q", "AGENTS.md", cwd=fin)
    world.git("commit", "-q", "-m", "Lose it", cwd=fin)
    (fin / "draft.md").write_text("unsaved\n")
    world.hub.bots = [dict(bot="ops", runner_id="live-1", config={}),
                      dict(bot="fin", runner_id="live-1", repository="acme/bot-fin", config={})]
    config = world.state / "runner.json"
    config.write_text(json.dumps(dict(runner_id="live-1", token=TOKEN, url=world.url, projects_dir=str(world.work), claim_work=True,
                                      browser=False, clean_caches=False)))
    config.chmod(0o600)
    log = world.root / "run.log"
    with log.open("w") as out:
        process = subprocess.Popen([RUNNER, "--config", config, "run"], cwd=world.root, env=world.env, stdout=out, stderr=out)
    try:
        def told():
            rows = [r for beat in world.hub.beats[-1:] for r in beat.get("repositories") or []]
            return any(r["full_name"] == "acme/live" and r["state"] == "cloned" and r["last_fetch"] for r in rows)
        end = time.monotonic() + 90
        while not told():
            assert process.poll() is None and time.monotonic() < end, (log.read_text()[-3000:], [b.get("repositories") for b in world.hub.beats])
            time.sleep(.2)
        assert (world.base("acme/live") / "README.md").exists()
        while world.git("rev-parse", "main", cwd=remote) != left:
            assert process.poll() is None and time.monotonic() < end, "the old commit stayed here: " + log.read_text()[-3000:]
            time.sleep(.2)
        while not (fin / "AGENTS.md").exists():
            assert process.poll() is None and time.monotonic() < end, "the folder stayed broken: " + log.read_text()[-3000:]
            time.sleep(.2)
        old, = world.work.glob("bot-fin.set-aside-*")
        assert (old / "draft.md").read_text() == "unsaved\n" and not (fin / "draft.md").exists()
        process.send_signal(signal.SIGTERM)
        assert process.wait(30) == 0, log.read_text()[-2000:]
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()
    print("PASS the hub hears of each clone, a bot's old commits go out, and a broken folder is cloned again")


def mirrors(world):
    name = "acme/site"
    source = world.publish(name)
    remote = world.root / "github/acme/site.git"
    world.hub.listed = [dict(full_name=name, default_branch="main", access="write")]
    seen, _ = world.look()
    assert seen[name]["state"] == "cloned", seen
    base = world.base(name)
    mirror = world.state / "mirrors/acme__site.git"
    assert world.git("rev-parse", "--is-bare-repository", cwd=mirror) == "true"
    assert world.git("remote", "get-url", "tico-mirror", cwd=base) == mirror.as_uri()
    assert world.git("remote", "get-url", "origin", cwd=base) == "https://github.com/acme/site.git"
    assert not (base / ".git/objects/info/alternates").exists()
    assert (mirror / "tico-fetched-at").is_file() and LENT not in (mirror / "config").read_text()

    def refresh(ok=True):
        result = subprocess.run([RUNNER, "mirror-refresh"], cwd=world.state, env=world.env, umask=0o077, capture_output=True,
                                input=json.dumps(dict(repository=name, token=LENT)), text=True, timeout=65)
        assert LENT not in result.stdout + result.stderr
        assert (result.returncode == 0) == ok, (result.stdout, result.stderr)
        return json.loads(result.stdout) if ok else None

    # Losing an empty refs folder should preserve the whole mirror before
    # rebuilding, but only after ruling out other users of its objects.
    # Git replaces packed-refs. A group-writable replacement would fail the
    # private-tree check before recovery ever examined the alternate or refs.
    world.git("pack-refs", "--all", "--prune", cwd=mirror, umask=0o077)
    saved = (mirror / "packed-refs").read_text()
    assert f"{world.git('rev-parse', 'HEAD', cwd=source)} refs/heads/main" in saved.splitlines()
    writable = [str(p.relative_to(mirror)) for p in mirror.rglob("*") if p.lstat().st_mode & 0o022]
    assert not writable, ("unexpected group or public write access", writable)
    for directory in ("heads", "tags", ""):
        place = mirror / "refs" / directory
        if place.is_dir():
            place.rmdir()
    probe = subprocess.run(["/usr/bin/git", f"--git-dir={mirror}", "rev-parse", "--is-bare-repository"],
                           cwd="/", env=dict(world.env, LC_ALL="C", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null"),
                           capture_output=True, text=True, timeout=10)
    assert probe.returncode == 128 and "not a git repository" in probe.stderr, (probe.returncode, probe.stderr)
    dependency = world.work / "other.git/objects/info/alternates"
    dependency.parent.mkdir(parents=True)
    dependency.write_text(str(mirror / "objects") + "\n")
    world.note(name, attempted_at=0, fetched_at=0)
    requests = len(world.github.asked)
    refused, _ = world.look()
    assert refused[name]["state"] == "failed" and not (mirror / "refs").exists(), refused
    assert len(world.github.asked) == requests, "a dependent mirror reached the remote proof"
    dependency.unlink()
    private = saved + "a" * 40 + " refs/heads/private\n"
    (mirror / "packed-refs").write_text(private)
    refused, _ = world.look(fresh=True)
    assert refused[name]["state"] == "failed" and not (mirror / "refs").exists(), refused
    assert (mirror / "packed-refs").read_text() == private
    assert len(world.github.asked) > requests, "packed refs were refused before checking publication"
    (mirror / "packed-refs").write_text(saved)
    repaired, _ = world.look(fresh=True)
    assert repaired[name]["state"] == "cloned", repaired
    backup, = mirror.parent.glob("acme__site.git.broken-*")
    assert (backup / "packed-refs").read_text() == saved
    assert world.git("rev-parse", "HEAD", cwd=mirror) == world.git("rev-parse", "HEAD", cwd=source)

    # The default branch changed before the hub's listing caught up.
    world.git("switch", "-qc", "trunk", cwd=source)
    tip = world.push(source, "new-file", "trunk")
    world.git("symbolic-ref", "HEAD", "refs/heads/trunk", cwd=remote)
    world.git("update-ref", "-d", "refs/heads/main", cwd=remote)
    answer = refresh()
    assert answer["refreshed"] and answer["default_branch"] == "trunk", answer
    assert world.git("rev-parse", "HEAD", cwd=mirror) == tip
    remote.rename(remote.with_suffix(".offline"))
    answer = refresh()
    assert answer["cached"] and "minutes old" in answer["warning"], answer
    # No turn socket is available. Use the last mirror, including the renamed
    # branch. No fetch from the origin should be attempted for a local copy.
    requests = len(world.github.asked)
    # The worktree command reads the turn lease on every hub request.
    lease = world.state / "offline-lease"
    lease.write_text(TOKEN)
    lease.chmod(0o600)
    env = dict(world.env, HUB_API_URL=world.url, HUB_TOKEN=f"tico-file:{lease}", HUB_WORKSPACE=str(world.work),
               HUB_BOT="demo", HUB_TASK_ID="offline")
    result = subprocess.run([RUNNER, "worktree", "add", name], cwd=world.work, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, (result.stdout, result.stderr)
    row = json.loads(result.stdout)
    report = world.hub.link_reports[-1]
    assert report["checkout_state"] == "ready" and report["state"] == "present" and not report["setup_pending"], report
    assert "local mirror" in row["warning"] and len(world.github.asked) == requests, row
    assert world.git("rev-parse", "HEAD", cwd=Path(row["workspace_path"])) == tip
    assert world.git("rev-parse", "origin/HEAD", cwd=base) == tip
    # An unexpected link blocks refresh before any request. Preserve the
    # entire mirror and the link for inspection.
    marker = mirror / "unexpected"
    marker.symlink_to(source / "README.md")
    refresh(False)
    assert marker.is_symlink() and len(world.github.asked) == requests
    assert world.git("rev-parse", "HEAD", cwd=mirror) == tip
    print("PASS mirror refresh, rename, offline worktree and refusal of a damaged mirror")


def main():
    with tempfile.TemporaryDirectory(prefix="mirror test ", dir=os.environ.get("RUNNER_TEMP")) as scratch:
        mirrors(World(Path(scratch).resolve()))
    with tempfile.TemporaryDirectory(prefix="repositories-", dir=os.environ.get("RUNNER_TEMP")) as scratch:
        world = World(Path(scratch).resolve())
        for part in (ahead, refused, unused, reported):
            part(world)


if __name__ == "__main__":
    main()
