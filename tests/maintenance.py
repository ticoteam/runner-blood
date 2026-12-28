"""Synthetic disk survey, publication restart and diagnostics retries."""
from collections import deque
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlsplit


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        endpoint = urlsplit(self.path)
        data = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        key = self.headers.get("Idempotency-Key")
        server = self.server
        status = 200
        result = {}
        if endpoint.path == "/api/v2/files/dates":
            body = json.loads(data)
            assert key.startswith("file-dates:demo:")
            assert all(set(file) == {"path", "digest", "modified"} for file in body["files"])
            server.dates.append(body)
            result["known"] = ["reports/known.txt"]
        elif endpoint.path == "/api/v2/files/uploads":
            assert self.headers.get_content_type() == "application/octet-stream"
            server.posts.append((key, parse_qs(endpoint.query), data))
            if server.statuses:
                status = server.statuses.popleft()
        elif endpoint.path == "/api/v2/attempts/run/diagnostics":
            server.diagnostics.append(json.loads(data))
            if server.statuses:
                status = server.statuses.popleft()
        else:
            status = 404
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(result).encode())


def space(root, run):
    assert run("sizes")["session_worktrees"]["bots"] == {}
    base = root / "sessions"
    first, second = base / "bot-alpha/a", base / "bot-alpha/b"
    first.mkdir(parents=True)
    second.mkdir()
    (base / "bot-.invalid/bad").mkdir(parents=True)
    sample = first / "sample"
    sample.write_bytes(b"x" * 8193)
    os.link(sample, second / "linked")
    (first / "link").symlink_to(second)
    (base / "bot-alpha/linked").symlink_to(first)
    expected = sum(path.stat().st_blocks * 512 for path in (first, second, sample))
    assert run("sizes")["session_worktrees"]["bots"] == {"alpha": {"count": 2, "bytes": expected}}
    if os.geteuid() != 0:
        second.chmod(0)
        try:
            sample.write_bytes(b"x" * 512)
            assert run("sizes")["session_worktrees"]["bots"]["alpha"]["bytes"] == expected
        finally:
            second.chmod(0o700)


def cleanup(root, run, fixture):
    gib = 1024 ** 3
    for volume, threshold in [(8, 2), (60, 10), (100, 15), (1024, 40)]:
        fixture(total_bytes=volume * gib, free_bytes=volume * gib)
        actual = run("clean")["cleanup"]["low_mark"]
        assert actual == min(volume * gib // 4, 40 * gib, max(10 * gib, volume * gib // 100 * 15))
        assert abs(actual - threshold * gib) < 100
    folder = root / "scratch"
    folder.mkdir()
    entries = []
    for name, age in (("six", 6), ("old", 25), ("fresh", 2), ("busy", 60), ("held", 60), ("link", 60)):
        path = folder / f"fixture-{name}.tmp"
        entries.append(dict(name=path.name, busy=name == "busy", held=name == "held"))
        if name == "link":
            path.symlink_to(root / "runner.sqlite")
            continue
        path.write_text("disposable")
        when = time.time() - age * 3600
        os.utime(path, (when, when))
    entries.append(dict(name="../runner.sqlite"))
    fixture(total_bytes=100 * gib, free_bytes=20 * gib, scratch=entries)
    first = run("clean")["cleanup"]
    assert first["removed"] == 1 and not first["still_low"]
    assert first["classes"] == [dict(kind="tmp", count=1, bytes=first["freed_bytes"])]
    assert first["free_after_bytes"] == first["free_before_bytes"] + first["freed_bytes"]
    assert (folder / "fixture-six.tmp").exists() and not (folder / "fixture-old.tmp").exists()
    fixture(free_bytes=gib)
    assert run("clean")["cleanup"]["removed"] == 1
    assert not (folder / "fixture-six.tmp").exists()
    for name in ["fresh", "busy", "held", "link"]:
        assert (folder / f"fixture-{name}.tmp").exists()
    assert (root / "runner.sqlite").is_file()
    tasks = ["done", "open", "unlisted", "live", "person", "veto", "reviewed", "locked"]
    links = [dict(path=f"tasks/{task}/repo", owner="bot:one", task_id=task,
                  task_status="doing" if task == "open" else "done",
                  state="removed" if task == "open" else "present")
             for task in tasks if task != "unlisted"]
    links.append(dict(path="tasks/person/owned", owner="person"))
    links.append(dict(path="tasks/veto/retained", owner="bot:two",
                      task_status="closed", detail_json={"cleanup_gave_up": True}))
    links.append(dict(path="tasks/locked/step", owner="bot:one", task_status="done", hub_step=True))
    files = []
    for task in tasks:
        path = folder / f"fixture-{task}.tmp"
        path.write_text("disposable")
        when = time.time() - 86400
        os.utime(path, (when, when))
        files.append(dict(name=path.name, task_folder=task))
    live = [dict(bot="bot:one", lane="task:parent", task={"id": "live"})]
    fixture(scratch=files, worktrees=links, live_turns=live,
            arriving_turns=[dict(bot="bot:qa", lane="task:reviewed")])
    task_report = run("clean")["cleanup"]
    assert task_report["removed"] == 1 and task_report["still_low"]
    assert task_report["classes"] == [dict(kind="finished_task_cache", count=1, bytes=task_report["freed_bytes"])]
    for task in tasks:
        assert (folder / f"fixture-{task}.tmp").exists() == (task != "done")
    for free, due in [(50, False), (20, True), (20, False), (10, True), (10, False), (20, False)]:
        fixture(free_bytes=free * gib)
        assert run("all")["cleanup"]["due"] is due


def publication(root, run, hub, db, fixture):
    reports = root / "publish/demo/reports"
    reports.mkdir(parents=True)
    document = reports / "new.pdf"
    content = b"synthetic\x00binary\xff"
    document.write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    fixture(file_commits={"reports/new.pdf": dict(sha="a" * 40, digest=digest, timestamp=1757000000)})
    assert not run("pending")["pending"]
    db.execute("INSERT INTO file_published VALUES('demo','reports/new.pdf',?)", (digest,))
    db.commit()
    (reports / "known.txt").write_text("dated")
    (reports / "empty.txt").touch()
    (reports / "program.txt").write_bytes(b"\x7fELF")
    (reports / "link.txt").symlink_to(document)
    (reports / "secret.txt").write_text("dummy")
    marker = reports.parent / ".tico-make-page-attempt"
    marker.touch()
    assert run("scan")["scan"]["queued"] == 0 and not hub.dates
    marker.unlink()
    assert run("scan")["scan"] == dict(queued=1, dated=1, refused=4)
    assert run("pending")["pending"]
    assert run("scan")["scan"]["queued"] == 0
    assert len(hub.dates) == 1
    assert db.execute("SELECT count(*) FROM file_refused").fetchone() == (4,)
    assert db.execute("SELECT rel FROM file_dated").fetchall() == [("reports/known.txt",)]
    hub.statuses.extend([503, 200])
    assert run("drain")["uploaded"] == 0
    assert run("drain")["uploaded"] == 1
    assert not run("pending")["pending"]
    assert hub.posts[0] == hub.posts[1]
    key, params, payload = hub.posts[0]
    path_hash = hashlib.sha256(b"reports/new.pdf").hexdigest()[:16]
    checksum = hashlib.sha256(content).hexdigest()[:32]
    assert key == f"file:demo:{path_hash}:{checksum}:t"
    assert payload == content and params["path"] == ["reports/new.pdf"]
    assert params["commit"] == ["a" * 40] and float(params["modified"][0]) == 1757000000
    document.write_text("second revision")
    assert run("scan")["scan"]["queued"] == 1
    document.write_text("third revision")
    assert run("drain")["uploaded"] == 0 and len(hub.posts) == 2
    assert db.execute("SELECT count(*) FROM file_outbox WHERE phase='stale'").fetchone() == (1,)
    assert run("scan")["scan"]["queued"] == 1
    hub.statuses.append(403)
    assert run("drain")["uploaded"] == 0
    assert hub.posts[-1][0] == hub.posts[-2][0] + ":not-synced"
    assert hub.posts[-1][1]["sync"] == ["failed"] and hub.posts[-1][2] == b""
    assert "commit" not in hub.posts[-2][1] and float(hub.posts[-2][1]["modified"][0]) > 1757000000
    assert db.execute("SELECT count(*) FROM file_outbox WHERE phase='failed'").fetchone() == (1,)


def diagnostics(run, fixture, hub, db):
    db.execute("INSERT INTO attempt_stderr(attempt_id,tail) VALUES('run','synthetic tail')")
    db.executemany("INSERT INTO attempt_failed_tools(attempt_id,item_id,detail) VALUES('run',?,?)",
                   [(item, json.dumps({"item_id": item})) for item in ("one", "two")])
    db.commit()
    assert run("diagnostics")["diagnostics"] is None and not hub.diagnostics
    fixture(run_diagnostics=True)
    hub.statuses.extend([503, 429, 200, 400])
    assert run("diagnostics")["diagnostics"] == 0
    assert run("diagnostics")["diagnostics"] == 2
    assert run("diagnostics")["diagnostics"] == 0
    assert hub.diagnostics == [{"tail": "synthetic tail"},
                               {"failed_tools": [{"item_id": "one"}, {"item_id": "two"}]}] * 2
    assert db.execute("SELECT uploaded FROM attempt_stderr").fetchone() == (1,)
    assert db.execute("SELECT sum(uploaded) FROM attempt_failed_tools").fetchone() == (2,)


def main(binary):
    with tempfile.TemporaryDirectory(prefix="blood-runner-", dir="/tmp") as work, \
            HTTPServer(("127.0.0.1", 0), Handler) as hub:
        hub.dates, hub.posts, hub.statuses, hub.diagnostics = [], [], deque(), []
        thread = threading.Thread(target=hub.serve_forever, daemon=True)
        thread.start()
        root = Path(work)
        (root / ".synthetic").touch()
        data = dict(runner_id="test", token="synthetic", synthetic={},
                    url=f"http://127.0.0.1:{hub.server_port}")

        def fixture(**values):
            data["synthetic"].update(values)
            (root / "runner.json").write_text(json.dumps(data))

        def run(action):
            proc = subprocess.run([binary, "maintenance", action], check=True, cwd=root,
                                  env={"HOME": work, "PATH": "/usr/bin:/bin"},
                                  stdout=subprocess.PIPE, timeout=15)
            return json.loads(proc.stdout)

        fixture()
        try:
            space(root, run)
            cleanup(root, run, fixture)
            db = sqlite3.connect(root / "runner.sqlite")
            try:
                publication(root, run, hub, db, fixture)
                diagnostics(run, fixture, hub, db)
                assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
            finally:
                db.close()
        finally:
            hub.shutdown()
            thread.join()


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(strict=True))
