#!/usr/bin/env python3
"""What `tico task worktree` marks for the turn that runs it.

The command is run as a turn runs it, against a synthetic hub on this computer. Until a
look at the turn's end, the mark is what keeps the commits of a checkout here."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading

RUNNER = Path(sys.argv[1]).resolve()
RUN = "run-1"
GRANTED = ["cred-acme"]
ENV = {
    "PATH": os.defpath, "HOME": "/dev/null", "LC_ALL": "C",
    "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
    "GIT_AUTHOR_NAME": "Fixture", "GIT_COMMITTER_NAME": "Fixture",
    "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
}


def git(path, *words):
    return subprocess.run(["git", *words], cwd=path, env=ENV, capture_output=True, text=True, timeout=20, check=True).stdout.strip()


def marks(root):
    return [json.loads(file.read_text()) for file in sorted(root.glob("projects/repos/*/.git/tico-unchecked-*"))]


class Hub(BaseHTTPRequestHandler):
    links, marks_at_attach = {}, []

    def do_GET(self):
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")
        route = self.path.removeprefix("/api/v2/")
        reply = {}
        if route == "runners/me/repositories":
            reply = dict(configured=False, repositories=[])
        elif route.endswith("/attach"):
            # From this answer on, the hub lists the checkout and a pass copies its commits.
            self.marks_at_attach.append(marks(self.root))
            reply = dict(link_id="link-attached", path=data["path"], branch=data["branch"], state="pending")
        elif route.endswith("/worktrees"):
            reply = dict(self.links[route.split("/")[1]], repo=data["repo"], checkout_state="queued")
        body = json.dumps(reply).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_POST = do_PATCH = do_GET

    def log_message(self, *_):
        pass


def main():
    wrong = []

    def expect(what, found, wanted):
        if found != wanted:
            wrong.append(what)
            print(f"{what}: {found}, not {wanted}")

    with tempfile.TemporaryDirectory() as folder:
        root = Hub.root = Path(folder).resolve()
        projects, notes = root / "projects", root / "turn-notes"
        for made in (projects, notes):
            made.mkdir()
        lease = root / "lease"
        lease.write_text("synthetic-turn")
        lease.chmod(0o600)
        (notes / f"turn-{RUN}").write_text(json.dumps(dict(bot="demo", granted=GRANTED)))
        (notes / "turn-other").write_text(json.dumps(dict(bot="another", granted=[])))
        origin = root / "origin.git"
        git(root, "init", "-q", "--bare", "-b", "main", str(origin))
        git(root, "clone", "-q", str(origin), "seed")
        git(root / "seed", "commit", "-q", "--allow-empty", "-m", "Start")
        git(root / "seed", "push", "-q", "origin", "HEAD:main")
        server = ThreadingHTTPServer(("127.0.0.1", 0), Hub)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def command(action, value, task):
            env = dict(ENV, HUB_API_URL=f"http://127.0.0.1:{server.server_port}", HUB_TOKEN=f"tico-file:{lease}", HUB_BOT="demo",
                       HUB_TASK_ID=task, HUB_WORKSPACE=str(projects), TICO_TURN_NOTES=str(notes))
            done = subprocess.run([RUNNER, "worktree", action, value], cwd=projects, env=env, capture_output=True, text=True, timeout=60)
            assert done.returncode == 0, (done.stdout, done.stderr)
            return Path(json.loads(done.stdout)["workspace_path"])

        def add(task):
            Hub.links[task] = dict(link_id="link-" + task, path=f"tasks/{task}/site", branch="tico/" + task, state="pending")
            return command("add", f"file://{origin}", task)

        whole = dict(run=RUN, since="", granted=GRANTED)
        first = add("one")
        expect("a new checkout", marks(root), [whole])

        # The next task's branch is here already, with a commit that this turn made in the first checkout.
        git(first, "switch", "-q", "-c", "tico/two")
        git(first, "commit", "-q", "--allow-empty", "-m", "Not looked at")
        git(first, "switch", "-q", "tico/one")
        second = add("two")
        assert git(second, "log", "-1", "--format=%s") == "Not looked at"
        expect("a checkout of a branch with commits", marks(root), [whole] * 2)

        # One that the turn made with Git itself, and committed in before the hub heard of it.
        by_hand = projects / "tasks/three/site"
        by_hand.parent.mkdir(parents=True)
        git(first, "worktree", "add", "-q", "-b", "tico/three", str(by_hand))
        git(by_hand, "commit", "-q", "--allow-empty", "-m", "Not looked at")
        assert command("attach", "tasks/three/site", "three") == by_hand
        expect("an attached checkout", marks(root), [whole] * 3)
        expect("the marks as the hub hears of an attached checkout", [len(found) for found in Hub.marks_at_attach], [3])
        server.shutdown()
    assert not wrong, wrong
    print("turn checkouts: ok")


if __name__ == "__main__":
    main()
