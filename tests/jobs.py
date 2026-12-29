"""Local-only CLI job scenarios with fresh private workspace and test hub."""

import base64
import fcntl
import hashlib
import io
import json
import os
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

RUNNER = Path(sys.argv[1]).resolve()
ID = "00000000-1111-2222-3333-444444444444"
JOB = f"/api/v2/runners/compute/{ID}"


class Hub(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, value, status=200):
        body = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in self.server.jobs:
            self.server.lookups.append(self.path)
            self.send(self.server.jobs[self.path])
        elif self.path == "/api/v2/runners/importers":
            self.server.queries += 1
            if self.server.importers:
                status, names = self.server.importers.pop(0)
                self.send({"importers": [dict(source=name) for name in names]}, status)
            else:
                self.send({"importers": [{"source": "zoom"}, {"source": "unsupported"}]})
        else:
            self.send({}, 404)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/api/v2/runner-claude-logins":
            assert data == {"live": []} and self.headers.get("Idempotency-Key")
            self.server.polls.append(data)
            self.send(self.server.poll, self.server.poll_status)
        elif self.path == "/api/v2/runner-inbox-rewrites/claim":
            self.server.claims += 1
            self.server.claim_times.append(time.monotonic())
            assert data == {}
            self.send({"job": self.server.pending.pop(0) if self.server.pending else None})
        elif self.path == "/api/v2/runner-inbox-rewrites/complete":
            self.server.receipts.append(data)
            self.server.receipt_times.append(time.monotonic())
            self.send({})
        elif self.path.endswith(("/background-done", "/late-reply")):
            self.server.notifications.append((self.path, self.headers.get("Idempotency-Key"), data))
            if self.server.on_wake:
                self.server.on_wake(data)
            self.send({"woke": self.server.woke}, 503 if self.server.silent else self.server.wake_status)
        elif self.path in self.server.jobs:
            item = (self.headers.get("Idempotency-Key"), data)
            if data.get("starting"):
                self.server.starts.append(item)
                if self.server.on_start:
                    self.server.on_start(self.path)
            elif data["state"] != "running":
                self.server.ends.append(item)
                if self.server.on_end:
                    self.server.on_end(data)
                if self.server.refuse_end:
                    self.send({}, 503)
                    return
            elif self.server.silent:
                self.send({}, 503)
                return
            self.send({"stop": False})
        elif self.path == "/api/v2/imports/sources/zoom/status":
            self.server.crashes.append(data)
            self.send({})
        else:
            self.send({}, 404)


@contextmanager
def machine(command):
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="blood-runner-") as tmp:
        root = Path(tmp)
        (root / ".synthetic").touch()
        with HTTPServer(("127.0.0.1", 0), Hub) as hub:
            hub.job = dict(id=ID, command=command, assigned_at="assignment-1", hours=1, memory_gb=0.25)
            hub.jobs, hub.lookups, hub.on_start, hub.on_end = {JOB: hub.job}, [], None, None
            hub.claims, hub.poll, hub.pending, hub.receipts = 0, {}, [], []
            hub.claim_times, hub.receipt_times = [], []
            hub.polls, hub.poll_status = [], 200
            hub.notifications = []
            hub.woke, hub.wake_status, hub.on_wake = True, 200, None
            hub.starts, hub.ends, hub.crashes = [], [], []
            hub.refuse_end = hub.silent = False
            hub.queries = 0
            hub.importers = []
            thread = Thread(target=hub.serve_forever, daemon=True)
            thread.start()

            def run(*events):
                lines = [json.dumps(dict(e, port=hub.server_port)) for e in events]
                result = subprocess.run(
                    [RUNNER, "jobs"], cwd=root, input="\n".join(lines), capture_output=True,
                    text=True, timeout=15, env={"PATH": os.defpath, "HOME": str(root),
                                              "FAKE_PRIVATE": "test", "CARGO": "fixture",
                                              "SYNTH_TOKEN_1": "fixture", "SYNTH_REPO_TOKEN": "fixture-marker-812"},
                )
                assert result.returncode == 0, result.returncode
                replies = [json.loads(line) for line in result.stdout.splitlines() if line.strip()]
                assert len(replies) == len(events)
                assert not any(reply["errors"] for reply in replies)
                return replies

            try:
                yield root, hub, run
            finally:
                hub.shutdown()
                thread.join()


def tick(now=0, stamp="assignment-1", stop=False, **kwargs):
    return dict(now_ms=now, compute_jobs=[dict(id=ID, stop=stop, assigned_at=stamp)], **kwargs)


def environment_and_retry():
    with machine("fixture:environment") as (root, hub, run):
        records = root / "compute-jobs"
        records.mkdir()
        untouched = root / "staging-target"
        untouched.write_text("untouched")
        reserved = records / (ID + ".json.next-0")
        reserved.symlink_to(untouched)
        hub.refuse_end = True
        replies = run(tick(), tick(100, wait_ms=100), tick(60099))
        assert len(hub.ends) == 1
        assert replies[0]["holds_restart"] and not replies[-1]["holds_restart"]
        assert replies[-1]["compute_running"] == [{"id": ID, "assigned_at": "assignment-1"}]
        expected = uuid.UUID(hashlib.sha256(f"start {ID} assignment-1".encode()).hexdigest()[:32])
        assert hub.starts[0][0] == str(expected)
        body = hub.ends[0][1]
        assert body["state"] == "done" and body["exit_code"] == 0, (body["state"], body["exit_code"])
        assert "HOME=<job>/work" in body["log"].splitlines() and "FAKE_PRIVATE" not in body["log"]
        assert "HUB_TOKEN" not in body["log"] and str(root) not in body["log"]
        assert (root / "jobs" / ID).is_dir()
        hub.refuse_end = False
        replies = run(tick(200), tick(300), tick(400))
        assert len(hub.starts) == 1 and hub.ends[1] == hub.ends[0]
        assert replies[-1]["compute_running"] == []
        assert not (root / "jobs" / ID).exists()
        assert reserved.is_symlink() and untouched.read_text() == "untouched"
        run({"compute_jobs": []})
        assert not (records / (ID + ".json")).exists()


def unassigned_environment():
    with machine("fixture:environment-failure") as (root, hub, run):
        del hub.job["assigned_at"]
        event = {"compute_jobs": [{"id": ID, "stop": False}]}
        run(event, dict(event, now_ms=300, wait_ms=300))
        assert [body for _, body in hub.starts] == [{"state": "running", "starting": True}]
        assert len(hub.ends) == 1
        report = hub.ends[0][1]
        assert (report["state"], report["exit_code"]) == ("failed", 3)
        assert "assigned_at" not in report and "failure_kind" not in report
        lines = report["log"].splitlines()
        assert lines[0] == "<job>/work" and "HOME=<job>/work" in lines
        assert all(name not in report["log"] for name in
                   ("SYNTH_TOKEN_1", "SYNTH_REPO_TOKEN", "FAKE_PRIVATE", "CARGO", str(root)))
        with tarfile.open(fileobj=io.BytesIO(base64.b64decode(report["output_base64"])), mode="r:gz") as tar:
            assert tar.getnames() == ["result.txt"] and tar.extractfile("result.txt").read() == b"hello\n"
        assert not (root / "jobs" / ID).exists()


def interrupted_progress():
    for restartable in (False, True):
        with machine("fixture:hold") as (root, hub, run):
            hub.job["restartable"] = restartable
            folder = root / "jobs" / ID
            run(tick())
            progress = folder / "work/progress"
            progress.write_text("7")
            run(tick(), tick(10), tick(20))
            assert len(hub.starts) == 1 and len(hub.ends) == 1
            end = hub.ends[0][1]
            assert (end["state"], end["failure_kind"], end["assigned_at"]) == (
                "failed", "runner_restart", "assignment-1")
            assert folder.exists() is restartable
            if not restartable:
                continue
            assert progress.read_text() == "7"
            hub.job.update(command="fixture:resume", assigned_at="replacement")
            run(tick(stamp="replacement"), tick(300, stamp="replacement", wait_ms=300),
                tick(400, stamp="replacement"))
            assert len(hub.starts) == len(hub.ends) == 2
            assert hub.starts[1][1] == {"state": "running", "starting": True, "assigned_at": "replacement"}
            assert hub.ends[1][1]["state"] == "done" and hub.ends[1][1]["log"] == "7"
            assert not folder.exists()


def planned_restart():
    with machine("fixture:until-release") as (root, hub, run):
        denied, allowed = (str(uuid.UUID(int=n)) for n in (2, 3))
        denied_path, allowed_path = (f"/api/v2/runners/compute/{job}" for job in (denied, allowed))
        hub.jobs[denied_path] = dict(hub.job, id=denied, assigned_at="denied")
        hub.jobs[allowed_path] = dict(hub.job, id=allowed, assigned_at="allowed",
                                      command="fixture:hold", restartable=True)

        def release(path):
            if path == allowed_path:
                (root / "jobs" / ID / "work/release").touch()

        hub.on_start = release
        closing = tick(10, closing=True)
        closing["compute_jobs"].extend([dict(id=denied, assigned_at="denied"),
                                        dict(id=allowed, assigned_at="allowed")])
        frames = run(tick(), tick(5, closing=True), closing, dict(closing, wait_ms=300, now_ms=310))
        assert [f["holds_restart"] for f in frames] == [True, True, True, False]
        assert denied_path in hub.lookups
        assert [body["assigned_at"] for _, body in hub.starts] == ["assignment-1", "allowed"]
        assert not (root / "compute-jobs" / (denied + ".json")).exists()
        assert not (root / "jobs" / denied).exists()
        assert len(hub.ends) == 1
        receipt = hub.ends[0][1]
        assert (receipt["state"], receipt["exit_code"], receipt["log"]) == ("done", 0, "once\n")
        assert frames[-1]["compute_running"] == [{"id": allowed, "assigned_at": "allowed"}]


def cancel_and_restart():
    with machine("fixture:hold") as (root, hub, run):
        assert not run(tick(closing=True))[0]["compute_running"]
        assert not hub.starts
        replies = run(tick(), tick(20, stop=True))
        assert replies[0]["holds_restart"] and not replies[-1]["compute_running"]
        assert hub.ends[-1][1]["state"] == "stopped"
        assert not (root / "jobs" / ID).exists()
        hub.job.update(assigned_at="two", restartable=True)
        assert not run(tick(stamp="two"))[0]["holds_restart"]
        # The previous CLI invocation ended with a persisted start but no receipt.
        run(tick(stamp="two"), tick(20, stamp="two"))
        assert len(hub.starts) == 2 and hub.ends[-1][1]["failure_kind"] == "runner_restart"
        assert (root / "jobs" / ID).is_dir()
        hub.job.update(assigned_at="three", command="fixture:failure")
        # The process group is ready at launch. waitpid(WNOHANG) may
        # still be pending on the first poll. The extra frames only poll
        # existing work and cannot start another assignment.
        replies = run(tick(stamp="three"), tick(20, stamp="three", wait_ms=100, fixture_measure_wait=True),
                      *(dict(now_ms=20 + i * 50, wait_ms=50) for i in range(1, 11)))
        print("replacement job", "starts", len(hub.starts), "ends", len(hub.ends),
              "first_wait_us", replies[1]["slept_us"], "pending_after_first", bool(replies[1]["compute_running"]),
              flush=True)
        assert len(hub.starts) == 3
        assert hub.starts[-1][1]["assigned_at"] == "three"
        assert len(hub.ends) == 3
        end = hub.ends[-1][1]
        assert end["assigned_at"] == "three"
        assert end["state"] == "failed"
        assert end["exit_code"] == 1
        assert not replies[-1]["compute_running"]
        assert not (root / "jobs" / ID).exists()


def limits_and_logs():
    with machine("fixture:hold") as (root, hub, run):
        hub.job["hours"] = 0.001
        run(tick(), tick(4000))
        assert hub.ends[-1][1]["reason"] == "It reached its limit of 0.001 hours"
        hub.job.update(assigned_at="two", command="fixture:long-log", hours=1)
        run(tick(stamp="two"), tick(100, stamp="two", wait_ms=100))
        log = hub.ends[-1][1]["log"]
        assert len(log) == 16000 and log.endswith("END\n")
        hub.job.update(assigned_at="three", command="fixture:hold")
        hub.silent = True
        frames = run(tick(stamp="three"), tick(1499999, stamp="three"), tick(1500000, stamp="three"))
        assert frames[-2]["compute_running"] and not frames[-1]["compute_running"]
        assert len(hub.ends) == 2 and (root / "jobs" / ID / "work").is_dir()
        assert not json.loads((root / "compute-jobs" / (ID + ".json")).read_text())["receipt"]
        hub.silent = False
        run(tick(stamp="three"), tick(10, stamp="three"))
        assert len(hub.starts) == len(hub.ends) == 3
        assert hub.ends[-1][1]["failure_kind"] == "runner_restart"


def budget_limits():
    gib = 1 << 30

    def observed(now, stamp, memory=0, total=100, free=50):
        event = tick(now, stamp=stamp, fixture_disk_total=total * gib, fixture_disk_free=free * gib)
        event["compute_jobs"][0]["fixture_memory_bytes"] = memory * gib
        return event

    with machine("fixture:hold") as (_, hub, run):
        hub.job.update(assigned_at="clock", memory_gb=1, hours=1)
        frames = run(tick(stamp="clock"), observed(60000, "clock", memory=1), observed(3600000, "clock"))
        assert frames[1]["compute_running"] and not frames[2]["compute_running"]
        assert hub.ends[-1][1]["reason"] == "It reached its limit of 1 hours"
        hub.job["assigned_at"] = "memory"
        frames = run(tick(stamp="memory"), observed(60000, "memory", memory=2))
        assert not frames[1]["compute_running"]
        report = hub.ends[-1][1]
        assert report["state"] == "failed" and "2.0 GB" in report["reason"] and "--memory" in report["reason"]
        assert "failure_kind" not in report
        for stamp, total, free in [("bytes", 100, 7), ("percent", 1000, 70)]:
            hub.job["assigned_at"] = stamp
            frames = run(tick(stamp=stamp), observed(100, stamp, total=total, free=total * 8 // 100),
                         observed(200, stamp, total=total, free=free))
            assert frames[1]["compute_running"] and not frames[2]["compute_running"]
            report = hub.ends[-1][1]
            assert report["failure_kind"] == "host_disk_pressure"
            assert report["reason"] == "Its computer ran short of disk space"


def replace_after_crash():
    with machine("fixture:hold") as (_, hub, run):
        run(tick())
        hub.job.update(assigned_at="two", command="fixture:success")
        frames = run(tick(stamp="two"), tick(10, stamp="two"),
                     tick(20, stamp="two"), tick(120, stamp="two", wait_ms=100))
        assert frames[0]["compute_running"][0]["assigned_at"] == "assignment-1"
        assert [data["assigned_at"] for _, data in hub.starts] == ["assignment-1", "two"]
        assert hub.ends[0][1]["failure_kind"] == "runner_restart"
        assert hub.ends[-1][1]["state"] == "done" and not frames[-1]["compute_running"]


def constraints():
    with machine("other command") as (_, hub, run):
        run(tick(), tick(20))
        assert not hub.starts and hub.ends[-1][1]["state"] == "failed"
        hub.job.update(command="fixture:hold", assigned_at="two", docker=True)
        result = run(tick(stamp="two"))[0]
        assert not result["compute_running"] and not result["readiness"]["compute"]["docker"]
        hub.job.update(docker=False)
        run(tick(stamp="two"), {"compute_jobs": [], "now_ms": 100})
        assert hub.ends[-1][1]["state"] == "stopped"


def archive_for_copy(data=b"synthetic payload\0"):
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w:gz", format=tarfile.USTAR_FORMAT) as tar:
        info = tarfile.TarInfo(name="input.txt")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return archive.getvalue()


def files():
    data = b"synthetic payload\0"
    with machine("fixture:copy") as (_, hub, run):
        hub.job.update(files_base64=base64.b64encode(archive_for_copy(data)).decode())
        run(tick(), tick(100, wait_ms=100))
        raw = base64.b64decode(hub.ends[-1][1]["output_base64"])
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
            assert tar.getnames() == ["result.txt"]
            assert tar.extractfile("result.txt").read() == data


def corrupt_files():
    with machine("fixture:copy") as (root, hub, run):
        for stamp, payload, reason in [
            ("bad-encoding", "%%%", "Its files could not be read"),
            ("bad-archive", base64.b64encode(b"not a tar").decode(), "Its files could not be unpacked"),
        ]:
            hub.job.update(assigned_at=stamp, files_base64=payload)
            run(tick(stamp=stamp), tick(100, stamp=stamp))
            report = hub.ends[-1][1]
            assert report["assigned_at"] == stamp and report["reason"].startswith(reason)
            assert report["state"] == "failed" and report["exit_code"] is None
            assert not report["output_base64"] and not (root / "jobs" / ID).exists()
        assert not hub.starts and len(hub.ends) == 2

    with machine("fixture:copy") as (root, hub, run):
        # A preexisting single-link input supplied by the synthetic checkout
        # remains authoritative. No input path can come from an archive.
        parent = root / "jobs" / ID / "work"
        parent.mkdir(parents=True)
        victim = root / "other"
        victim.write_text("unchanged")
        (parent / "input.txt").symlink_to(victim)
        hub.job.update(files_base64=base64.b64encode(archive_for_copy()).decode())
        run(tick(), tick(100))
        assert not hub.starts and "unpacked" in hub.ends[-1][1]["reason"]
        assert victim.read_text() == "unchanged"


def simulated_placement():
    with machine("fixture:hold") as (root, hub, run):
        hub.job.update(docker=True, disk_gb=0.000001)

        # Empty directories can consume zero allocated blocks on macOS.
        # Put the same real, non-sparse payload in the held job on each OS.
        def allocate(_):
            path = root / "jobs" / ID / "work" / "fixture-data"
            with path.open("xb") as output:
                output.write(bytes(range(256)) * 64)
                output.flush()
                os.fsync(output.fileno())
            assert path.stat().st_blocks * 512 > 1074

        hub.on_start = allocate
        frames = run(tick(fixture_container=True, fixture_residue=1), tick(10, fixture_residue=0),
                     tick(100, fixture_disk_pressure=True))
        assert not frames[0]["compute_running"] and frames[0]["readiness"]["compute"]["residue"] == 1
        assert len(hub.starts) == 1 and frames[1]["compute_running"]
        assert not frames[1]["readiness"]["compute"]["fixture_available"]
        assert frames[2]["readiness"]["compute"]["fixture_available"]
        assert hub.ends[-1][1]["failure_kind"] == "disk_quota"
        assert not (root / "jobs" / ID).exists()

        hub.job.update(disk_gb=2, assigned_at="second")
        run(tick(stamp="second", fixture_container=True), tick(100, stamp="second", fixture_disk_pressure=True))
        assert len(hub.ends) == 2
        assert hub.ends[-1][1]["failure_kind"] == "host_disk_pressure"
        assert not (root / "jobs" / ID).exists()


def search_pressure():
    with machine("fixture:hold") as (_, hub, run):
        event = tick(10, fixture_disk_busy=True)
        event["compute_jobs"][0]["fixture_search"] = ["find", "/fixture/workspace"]
        frames = run(tick(), event, dict(event, now_ms=20))
        assert frames[1]["compute_running"] and not frames[2]["compute_running"]
        assert hub.ends[-1][1]["state"] == "stopped"


def abandoned_checkout():
    with machine("fixture:hold") as (root, hub, run):
        records = root / "compute-jobs"
        stage = records / (ID + ".checkout")
        (stage / "objects").mkdir(parents=True)
        unrelated = records / "unrelated.checkout"
        unrelated.mkdir()
        link = records / (str(uuid.UUID(int=4)) + ".checkout")
        link.symlink_to(unrelated, target_is_directory=True)
        run({}, tick(closing=True))
        assert stage.is_dir() and not hub.starts
        run({"compute_jobs": []})
        assert not stage.exists() and unrelated.is_dir() and link.is_symlink()
        assert not hub.starts and not hub.ends


def abandoned_jobs():
    with machine("fixture:hold") as (root, hub, run):
        current, gone, ended, fetching, linked = [ID] + [str(uuid.UUID(int=n)) for n in range(2, 6)]
        records, folders = root / "compute-jobs", root / "jobs"
        records.mkdir()
        folders.mkdir()
        for name in (current, gone, "notes"):
            (folders / name).mkdir()
        for name in (current, gone, ended, linked):
            (records / (name + ".json")).write_text("{}")
        for name in (current, fetching):
            (records / (name + ".checkout")).mkdir()
        (folders / linked).symlink_to(folders / "notes", target_is_directory=True)
        locked = folders / gone / "work"
        locked.mkdir()
        (locked / "kept").write_text("x")
        (locked / "link").symlink_to(folders / "notes", target_is_directory=True)
        (folders / "notes/keep").write_text("untouched")
        try:
            locked.chmod(0o500)
            run({}, {"compute_jobs": [{"missing": "id"}]})
            assert (locked / "kept").read_text() == "x"
            assert (records / (ended + ".json")).is_file()
            run(tick(closing=True))
            assert not (folders / gone).exists()
            assert (folders / current).is_dir()
            assert (folders / linked).is_symlink()
            assert (folders / "notes/keep").read_text() == "untouched"
            assert {p.name for p in records.iterdir()} == {
                current + ".json", current + ".checkout", linked + ".json"
            }
            # Repeated cleanup also forgets a record whose folder never existed.
            (records / (gone + ".json")).write_text("{}")
            run(tick(closing=True))
            assert not (records / (gone + ".json")).exists()
            assert not hub.starts and not hub.ends
        finally:
            if locked.is_dir():
                locked.chmod(0o700)

    with machine("fixture:hold") as (root, hub, run):
        folder = root / "jobs" / ID
        (folder / "work").mkdir(parents=True)
        hub.jobs.clear()
        run(tick())
        assert not folder.exists() and not hub.starts and not hub.ends


def job_checkout():
    from worktrees import git, invoke

    with machine("fixture:hold") as (root, hub, run):
        name = "fixture/app.js"
        first = invoke(root, "sync", name=name)["head"]
        base = root / "repos/fixture__app.js"
        mirror = root / "mirrors/fixture__app.js.git"
        original = (base / "fixture.txt").read_bytes()
        (base / "fixture.txt").write_text("synthetic second revision")
        git(base, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "commit", "-am", "Second snapshot")
        head = invoke(root, "sync", name=name)["head"]
        git(mirror, "branch", "fixture-other-branch", head)
        assert first != head
        hub.job.update(repo=name, revision=head, restartable=True)
        result = run(tick())
        assert result[0]["compute_running"]
        folder = root / "jobs" / ID / "work"

        def inspect(revision, content):
            assert (folder / "fixture.txt").read_bytes() == content
            assert (folder / ".git/HEAD").read_text().strip() == revision
            assert git(folder, "rev-list", "HEAD") == revision
            assert not git(folder, "remote") and not git(folder, "for-each-ref")
            assert not (folder / ".git/FETCH_HEAD").exists()
            excluded = [b"SYNTH_REPO_TOKEN", b"fixture-marker-812", b"fixture-other-branch",
                        b"[remote", os.fsencode(mirror.resolve())]
            for path in folder.rglob("*"):
                assert not path.is_symlink()
                if path.is_file():
                    raw = path.read_bytes()
                    assert not any(marker in raw for marker in excluded), "unexpected checkout metadata"

        inspect(head, b"synthetic second revision")
        run(tick(), tick(20))
        assert hub.ends[-1][1]["failure_kind"] == "runner_restart"
        assert not folder.exists()
        hub.job.update(assigned_at="two", revision=first)
        run(tick(stamp="two"))
        inspect(first, original)
        run(tick(stamp="two"), tick(30, stamp="two"))
        assert not folder.exists() and len(hub.starts) == 2

        def refused(stamp, repo, revision):
            hub.job.update(assigned_at=stamp, repo=repo, revision=revision)
            before = len(hub.ends)
            run(tick(stamp=stamp), tick(10, stamp=stamp))
            assert len(hub.starts) == 2 and len(hub.ends) == before + 1
            assert hub.ends[-1][1]["state"] == "failed" and not folder.exists()

        refused("missing", name, "0" * 40)
        refused("malformed", name, "main")
        for index, bad in enumerate(["fixture", "--upload-pack=x/y", "fixture/../x", "fixture/a b", "../x/y"]):
            refused(f"bad-{index}", bad, first)
        git(mirror, "update-ref", "refs/heads/main", first, head)
        refused("unpublished", name, head)
        (mirror / "tico-managed").write_text("another-fixture")
        refused("wrong-owner", name, first)


def side_jobs():
    with machine("fixture:hold") as (_, hub, run):
        result = run(
            dict(side_jobs=True, relays_pushed=True, fixture_crash="importers", fixture_close=True),
            dict(now_ms=100, wait_ms=100), dict(now_ms=10100),
            dict(now_ms=60100), dict(now_ms=60200, importers_hint=True),
            dict(now_ms=60300, side_jobs=False),
        )
        assert result[0]["side_jobs"]["sources"] == ["zoom"]
        assert result[0]["side_jobs"]["close-calls"]
        assert len(hub.crashes) == 1 and hub.queries == 2
        assert result[1]["side_jobs"]["retry_at"] == 10100
        assert result[2]["side_jobs"]["importers"]
        assert not result[-1]["side_jobs"]["importers"]
        assert not result[-1]["side_jobs"]["close-calls"]


def importer_schedule():
    with machine("fixture:hold") as (_, hub, run):
        hub.importers = [(200, ["granola"]), (200, []), (200, []), (200, ["granola"]),
                         (200, ["granola"]), (503, []), (403, [])]
        frames = run(dict(side_jobs=True), dict(now_ms=59999), dict(now_ms=60000),
                     dict(now_ms=120000, relays_pushed=True), dict(now_ms=240000),
                     dict(now_ms=240001, importers_hint=True), dict(now_ms=540000),
                     dict(now_ms=540001), dict(now_ms=600001, relays_pushed=False),
                     dict(now_ms=600002))
        assert [f["side_jobs"]["sources"] for f in frames] == [
            ["granola"], ["granola"], [], [], [], ["granola"], ["granola"], ["granola"], ["granola"], []
        ]
        assert hub.queries == 7 and not hub.importers
        assert frames[-2]["side_jobs"]["importers"] and not frames[-1]["side_jobs"]["importers"]


def rewrite(runtime, scenario="ok", model=None):
    if runtime == "claude":
        sub = dict(runtime="claude", kind="claude_token", value="synthetic", env="CLAUDE_CODE_OAUTH_TOKEN")
        default = "claude-sonnet-5-6"
    elif runtime == "codex":
        auth = dict(auth_mode="chatgptAuthTokens", tokens=dict(account_id="fixture", access_token="synthetic"))
        sub = dict(runtime="codex", kind="codex_login", file="auth.json", value=json.dumps(auth))
        default = "gpt-fixture"
    else:
        sub = dict(runtime="antigravity", kind="antigravity_login", file="antigravity-cli/antigravity-oauth-token",
                   value=json.dumps(dict(token=dict(access_token="synthetic"))))
        default = "gemini-fixture"
    return dict(id=f"{runtime}-{scenario}", model=model or default, system="Rewrite the question",
                source=json.dumps(dict(question="  continue  ", scenario=scenario)), subscription=sub)


def steps(count, delta=10):
    return [dict(wait_ms=5, now_ms=i * delta) for i in range(1, count + 1)]


def fake_rewriter(root):
    script = root / "fake-rewriter"
    # Use the hosted test interpreter directly. A platform launcher may
    # augment the deliberately tiny environment before the fixture sees it.
    interpreter = Path(sys.executable).resolve(strict=True)
    assert interpreter.is_file() and not any(ch.isspace() for ch in str(interpreter))
    header, body = Path(__file__).with_name("fake-rewriter").read_bytes().split(b"\n", 1)
    assert header == b"#!/usr/bin/python3 -I"
    if sys.platform == "darwin":
        # Derive a strict baseline from an isolated control process. Only
        # the comparison digest enters the disposable copy of the peer.
        probe = ("import os,json,hashlib; "
                 "d={k:v for k,v in os.environ.items() if k != 'LC_CTYPE'}; "
                 "print(hashlib.sha256(json.dumps(d,sort_keys=True).encode()).hexdigest() if d else '')")
        digest = subprocess.check_output([interpreter, "-IB", "-c", probe], env={}, cwd=root).strip()
        assert len(digest) in (0, 64) and body.count(b'baseline = ""') == 1
        body = body.replace(b'baseline = ""', b'baseline = "' + digest + b'"')
    script.write_bytes(b"#!" + os.fsencode(interpreter) + b" -IB\n" + body)
    script.chmod(0o700)


def rewrites():
    with machine("fixture:success") as (root, hub, run):
        fake_rewriter(root)
        for trigger in [None, False, "true", 1]:
            hub.poll = {"inbox_rewrites": trigger}
            run(dict(fixture_poll_inbox=True), *steps(12))
            assert hub.claims == 0
        assert len(hub.polls) == 4
        hub.poll = {"inbox_rewrites": True}
        for status in (404, 405, 422):
            hub.polls, hub.poll_status = [], status
            frames = run(dict(fixture_poll_inbox=True, now_ms=0), *steps(20),
                         dict(fixture_poll_inbox=True, now_ms=599999),
                         *[dict(wait_ms=5, now_ms=600500+i) for i in range(20)])
            assert not frames[21]["inbox_busy"] and frames[22]["inbox_busy"]
            assert len(hub.polls) == 2 and hub.claims == 0
        hub.poll_status = 200
        cases = [
            rewrite("claude"), rewrite("claude", "other", "claude-haiku-5-5"),
            rewrite("claude", "default", "claude-opus-5"), rewrite("codex"), rewrite("antigravity"),
            rewrite("claude", "error"), rewrite("claude", "bad-output"), rewrite("claude", "fail"),
            rewrite("codex", "agency"), rewrite("codex", "tool"), rewrite("codex", "large"),
            rewrite("antigravity", "tool"), rewrite("antigravity", "wrong"), rewrite("antigravity", "quota"),
            rewrite("antigravity", "bad", "gemini-orchestrator"), rewrite("claude", "bad", "gpt-4"),
            dict(rewrite("claude"), id="non-json", source="not-json"),
        ]
        hub.pending = list(cases)
        sequence = [dict(step, fixture_measure_wait=True) for step in steps(450)]
        replied = None
        slept_ms = None
        began = time.monotonic()
        try:
            frames = run(dict(fixture_poll_inbox=True), *sequence)
            slept_ms = sum(frame["slept_us"] for frame in frames[1:]) / 1000
            replied = len(frames)
        except subprocess.TimeoutExpired as error:
            # A lower bound when the runner buffers stdout. No raw output.
            replied = sum(bool(line.strip()) for line in (error.stdout or b"").split(b"\n")[:-1])
            raise
        finally:
            claimed = [round(at - began, 3) for at in hub.claim_times]
            settled = [round(at - began, 3) for at in hub.receipt_times]
            print(f"rewrite queue elapsed_s={time.monotonic()-began:.3f} "
                  f"claims={hub.claims} pending={len(hub.pending)} receipts={len(hub.receipts)} "
                  f"expected={len(cases)} frames_seen={replied} requested_ms=2250 slept_ms={slept_ms} "
                  f"claim_s={claimed} receipt_s={settled}", flush=True)
        assert [r["id"] for r in hub.receipts] == [item["id"] for item in cases]
        failures = [i for i, row in enumerate(hub.receipts[:5]) if not isinstance(row["result"], str)]
        exits = [row["rewrite_exit"] for row in frames if row["rewrite_exit"] is not None]
        assert not failures, ("rewrite case indices", failures, "child exits", exits)
        assert all(json.loads(r["result"]) == {"ask": "Continue?"} for r in hub.receipts[:5])
        assert all(r["result"] is None for r in hub.receipts[5:])
        assert frames[0]["holds_restart"] and not frames[-1]["inbox_busy"]
        assert not (root / "jobs/inbox").exists()
        hub.pending = [rewrite("codex", "wait")]
        run(dict(inbox_rewrites=True), *steps(60, 1000))
        assert hub.receipts[-1] == {"id": "codex-wait", "result": None}
        assert not (root / "jobs/inbox").exists()


def rewrite_budget():
    with machine("fixture:success") as (_, hub, run):
        # Invalid requests settle with null without executing a provider.
        hub.pending = [dict(id=str(i)) for i in range(30)]
        run(dict(inbox_rewrites=True), *steps(240))
        assert len(hub.receipts) == 24 and hub.claims == 24
        run(dict(inbox_rewrites=True), *steps(20, 81000))
        assert len(hub.receipts) == 25
        hub.pending += [dict(id=str(i)) for i in range(30, 55)]
        run(dict(inbox_rewrites=True), dict(inbox_rewrites=True), *steps(360))
        assert not hub.pending and [r["id"] for r in hub.receipts] == [str(i) for i in range(55)]


WITHHELD = ("[output withheld: the runner restarted while this command ran, and no longer holds "
            "the run's secrets to redact it]")


def keep(aid, **fields):
    fields.setdefault("description", "Check synthetic-private")
    return dict(id=aid, bot="bot", conversation_id="task:t7", fixture_background=fields)


def background():
    with machine("fixture:hold") as (root, hub, run):
        command = keep("a", command="fixture:hold", limit_ms=250, secrets=True)
        late = keep("b", late=True, text="late synthetic-private", asked=["synthetic-private", "continue"])
        hub.silent = True
        frames = run(dict(fixture_watches=[command, late]), dict(now_ms=249), dict(now_ms=250))
        assert [r["watching"] for r in frames] == [2, 2, 2]
        assert [e[1] for e in hub.notifications] == ["late-reply:b", "background-done:a"]
        assert hub.notifications[1][2]["commands"][0]["killed"]
        disk = (root / "background.json").read_text()
        assert "synthetic-private" not in disk and "pid" not in disk
        assert [row["aid"] for row in json.loads(disk)] == ["a"] and "late" not in disk
        hub.silent = False
        frames = run(dict(now_ms=300), dict(now_ms=400))
        assert frames[-1]["watching"] == 0 and frames[-1]["wakes"] == 1
        assert len(hub.notifications) == 3
        path, key, report = hub.notifications[2]
        assert path == "/api/v2/attempts/a/background-done" and key == "background-done:a"
        assert report["commands"][0]["tail"] == WITHHELD
        assert hub.notifications[0][2]["asked"] == ["[redacted]", "continue"]
        assert "synthetic-private" not in json.dumps(hub.notifications)
        ok = keep("c", command="fixture:success")
        run(dict(fixture_watches=[ok]), dict(now_ms=100, wait_ms=100))
        report = hub.notifications[-1][2]["commands"][0]
        assert report["exit"] == 0 and "fixture complete" in report["tail"]
        assert report["description"] == "Check [redacted]"
        legacy = dict(aid="old", bot="bot", description="sensitive legacy text")
        (root / "background.json").write_text(json.dumps([legacy]))
        run({})
        report = hub.notifications[-1][2]["commands"][0]
        assert report["description"] == "A background command" and "withheld" in report["tail"]


def late_reply():
    attempt = keep("a-late", late=True, text="Pushed with synthetic-private.",
                   asked=["Run deploy synthetic-private"])
    event = dict(fixture_watches=[attempt])
    with machine("fixture:hold") as (root, hub, run):
        assert run(event, {})[-1]["wakes"] == 1
        assert hub.notifications == [("/api/v2/attempts/a-late/late-reply", "late-reply:a-late",
                                      dict(text="Pushed with [redacted].", asked=["Run deploy [redacted]"]))]
        assert not (root / "background.json").exists()
        hub.woke = False
        assert not run(event)[0]["wakes"] and len(hub.notifications) == 2
        hub.wake_status = 403
        assert not run(event, dict(now_ms=10000))[-1]["watching"] and len(hub.notifications) == 3
        hub.wake_status = 429
        frames = run(event, dict(now_ms=9999), *(dict(now_ms=n * 10000) for n in range(1, 8)))
        assert [f["watching"] for f in frames] == [1, 1, 1, 1, 1, 1, 0, 0, 0]
        assert len(hub.notifications) == 9
        assert all(post == hub.notifications[0] for post in hub.notifications)


def watch_redaction():
    attempt = keep("summary", command="fixture:summary", secrets=True,
                   description="Deploy with synthetic-private")
    event = dict(fixture_watches=[attempt])
    with machine("fixture:hold") as (root, hub, run):
        run(event, dict(wait_ms=300, now_ms=300))
        assert len(hub.notifications) == 1
        path, key, data = hub.notifications[0]
        assert (path, key) == ("/api/v2/attempts/summary/background-done", "background-done:summary")
        assert data["commands"] == [dict(description="Deploy with [redacted]", exit=0, killed=False,
                                         ci_watch=None, tail="token=[redacted]\n12 passed\n")]
        hub.silent = True
        run(event, dict(wait_ms=300, now_ms=300))
        saved = (root / "background.json").read_text()
        assert "synthetic-private" not in saved and json.loads(saved)[0]["commands"][0]["exit"] == 0
        hub.silent = False
        hub.notifications.clear()
        run({}, {})
        assert hub.notifications == [(path, key, dict(commands=[dict(data["commands"][0], tail=WITHHELD)]))]
        assert "synthetic-private" not in json.dumps(hub.notifications)

        private = root / "never-read"
        private.write_text("raw legacy output")
        legacy = dict(aid="old", bot="bot", session="task:t7",
                      commands=[dict(description="raw legacy text", command="raw command",
                                     pid=os.getpid(), output_file=str(private), kept_at=1.0)])
        (root / "background.json").write_text(json.dumps([legacy]))
        hub.silent = True
        frame = run(dict(fixture_reminder=dict(bot="bot", session="task:t7")))[0]
        assert '"A background command"' in frame["reminder"] and "Do not start them again." in frame["reminder"]
        disk = (root / "background.json").read_text()
        assert json.loads(disk)[0]["secrets"] is True and "pid" not in disk and "output_file" not in disk
        assert hub.notifications[-1][2]["commands"] == [
            dict(description="A background command", exit=None, killed=False, ci_watch=None, tail=WITHHELD)
        ]
        assert all("raw " not in s for s in (disk, frame["reminder"], json.dumps(hub.notifications)))


def grouped_watches():
    with machine("fixture:hold") as (root, hub, run):
        query = dict(fixture_reminder=dict(bot="bot", session="task:t7"))
        event = dict(fixture_watches=[keep("one", limit_ms=1000, kept=[
            dict(command="fixture:success", description="例" * 320, ci_watch=True),
            dict(command="fixture:failure", description="failed"),
            dict(command="fixture:hold", description="pending"),
        ])])
        hub.silent = True
        frames = run(event, dict(now_ms=100, wait_ms=300), dict(query, now_ms=200),
                     dict(fixture_reminder=dict(bot="other", session="task:t7"), now_ms=300),
                     dict(fixture_reminder=dict(bot="bot", session="other"), now_ms=400),
                     dict(now_ms=1000), dict(now_ms=10999), dict(now_ms=11000))
        assert '"pending"' in frames[2]["reminder"] and "failed" not in frames[2]["reminder"]
        assert all(not f["reminder"] for f in frames[3:5])
        assert len(hub.notifications) == 2 and hub.notifications[0] == hub.notifications[1]
        commands = hub.notifications[0][2]["commands"]
        assert commands[0]["ci_watch"] is True and commands[0]["description"] == "例" * 300
        assert [(c["exit"], c["killed"]) for c in commands] == [(0, False), (1, False), (None, True)]
        hub.silent = False
        frames = run({}, {})
        assert len(hub.notifications) == 3 and hub.notifications[2] == hub.notifications[0]
        assert frames[-1]["wakes"] == 1 and not list((root / "jobs").glob("watch-*"))
        mixed = keep("bad", kept=[dict(command="fixture:hold"), dict(command="not a fixture")])
        assert not run(dict(fixture_watches=[mixed]))[0]["watching"]
        assert not list((root / "jobs").glob("watch-*"))

        # Crash after one member ended, before the group's last child exited.
        run(event, dict(now_ms=300, wait_ms=300))
        saved = json.loads((root / "background.json").read_text())[0]["commands"]
        assert [row.get("exit") for row in saved] == [0, 1, None]
        assert saved[0]["ended"] is not None and saved[2].get("ended") is None
        assert len(hub.notifications) == 3
        assert run({}, {})[-1]["wakes"] == 1 and len(hub.notifications) == 4
        recovered = hub.notifications[-1][2]["commands"]
        assert [(c["exit"], c["killed"]) for c in recovered] == [(0, False), (1, False), (None, False)]


FAMILY_READY = "leader ready\nchild ready\ngrandchild ready\n"


def group_locks(directory):
    held = []
    for name in ("leader", "child", "grandchild"):
        with (directory / (name + ".lock")).open("rb") as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                held.append(True)
            else:
                held.append(False)
    return held


def stopped_group(directory):
    assert (directory / "output.log").read_text() == FAMILY_READY
    deadline = time.monotonic() + 1
    while True:
        locks = group_locks(directory)
        if not any(locks) or time.monotonic() >= deadline:
            return locks
        time.sleep(.01)


def stop_family():
    with machine("fixture:family") as (root, hub, run):
        observations = []
        directory = root / "jobs" / ID / "tmp"
        hub.on_end = lambda _: observations.append(stopped_group(directory))
        frames = run(tick(), tick(1, stop=True))
        assert observations == [[False, False, False]]
        assert frames[1]["termination_signal"] == signal.SIGKILL and not frames[1]["compute_running"]
        assert len(hub.ends) == 1 and hub.ends[0][1]["state"] == "stopped"
        assert hub.ends[0][1]["log"] == FAMILY_READY and not directory.exists()


def independent_session():
    with machine("fixture:success") as (root, hub, run):
        # This peer inherits the caller's session. The launcher checks its
        # new session before confirming any job start, including success.
        with subprocess.Popen(["/bin/sleep", "15"], cwd=root, env={"PATH": os.defpath}) as peer:
            try:
                run(tick(), tick(300, wait_ms=300))
                assert hub.ends[-1][1]["state"] == "done"
                assert peer.poll() is None and os.getsid(peer.pid) == os.getsid(0)
                hub.job.update(assigned_at="two", command="fixture:terminate")
                frames = run(tick(stamp="two"), tick(300, stamp="two", wait_ms=300))
                report = hub.ends[-1][1]
                assert report["state"] == "failed" and report["exit_code"] is None
                assert report["reason"] == f"Ended by signal {int(signal.SIGTERM)}"
                assert frames[-1]["termination_signal"] == signal.SIGTERM and peer.poll() is None
            finally:
                if peer.poll() is None:
                    peer.terminate()
                peer.wait(timeout=3)


def watch_groups_stop():
    with machine("fixture:hold") as (root, hub, run):
        observations = []

        def directory(aid):
            digest = hashlib.sha256(f"background {aid} fixture".encode()).hexdigest()[:32]
            return root / "jobs" / f"watch-{uuid.UUID(digest)}" / "tmp"

        def observe(_):
            short = stopped_group(directory("short"))
            other = directory("other")
            assert (other / "output.log").read_text() == FAMILY_READY
            observations.append((short, group_locks(other)))

        hub.on_wake = observe
        frames = run(dict(fixture_watches=[keep("short", command="fixture:family", limit_ms=500),
                                          keep("other", command="fixture:family", limit_ms=5000)]),
                     dict(now_ms=500))
        assert [f["watching"] for f in frames] == [2, 1]
        assert frames[1]["termination_signal"] == signal.SIGKILL
        assert observations == [([False] * 3, [True] * 3)]
        assert len(hub.notifications) == 1 and hub.notifications[0][1] == "background-done:short"
        command = hub.notifications[0][2]["commands"][0]
        assert command["killed"] is True and command["tail"] == FAMILY_READY and command["exit"] is None


if __name__ == "__main__":
    for case in (environment_and_retry, unassigned_environment, interrupted_progress, planned_restart,
                 cancel_and_restart, replace_after_crash, limits_and_logs, budget_limits, constraints, files, corrupt_files,
                 stop_family, independent_session, side_jobs, importer_schedule,
                 rewrites, rewrite_budget, job_checkout, abandoned_checkout, abandoned_jobs, simulated_placement,
                 background, late_reply, watch_redaction, grouped_watches, watch_groups_stop, search_pressure):
        case()
        print("PASS", case.__name__)
